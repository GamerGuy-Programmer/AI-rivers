package com.gamerguyprogrammer.airivers

import org.json.JSONObject
import java.util.UUID

class PhoneController(private val storage: SecureStorage) {
    private val identity: IdentityKeys = loadOrCreateIdentity()
    var agentId: String? = storage.getText("phone.agent_id")
    var pairingCode: String? = storage.getText("phone.pairing_code")
    private var helloNonce: String? = storage.getText("phone.hello_nonce")
    var channel: SecureChannel? = storage.getText("phone.channel")?.let { SecureChannel.importState(JSONObject(it)) }
    var relay: RelayClient? = null

    init {
        val url = storage.getText("relay.url")
        val token = storage.getText("relay.token")
        if (url != null && token != null) relay = RelayClient(url, token, identity.deviceId)
    }

    val deviceId: String get() = identity.deviceId

    private fun loadOrCreateIdentity(): IdentityKeys {
        val raw = storage.getText("phone.identity")
        if (raw != null) {
            val value = JSONObject(raw)
            return IdentityKeys(
                value.getString("device_id"),
                Crypto.b64decode(value.getString("private_key")),
                Crypto.b64decode(value.getString("public_key")),
            )
        }
        val identity = Crypto.generateIdentity("phone")
        storage.setText("phone.identity", JSONObject()
            .put("device_id", identity.deviceId)
            .put("private_key", Crypto.b64encode(identity.privateKey))
            .put("public_key", Crypto.b64encode(identity.publicKey))
            .toString())
        return identity
    }

    private fun saveChannel() {
        channel?.let { storage.setText("phone.channel", it.exportState().toString()) }
    }

    fun configureRelay(url: String, token: String) {
        val client = RelayClient(url, token, identity.deviceId)
        storage.setText("relay.url", url)
        storage.setText("relay.token", token)
        relay = client
    }

    fun pair(code: String, agentId: String) {
        val client = relay ?: throw IllegalStateException("Configure the relay first")
        this.agentId = agentId
        this.pairingCode = code
        storage.setText("phone.agent_id", agentId)
        storage.setText("phone.pairing_code", code)
        val hello = Crypto.makePairingHello(identity, agentId, code)
        helloNonce = hello.getJSONObject("payload").getString("nonce")
        storage.setText("phone.hello_nonce", helloNonce!!)
        client.send(hello)
        val deadline = System.currentTimeMillis() + 15000
        while (System.currentTimeMillis() < deadline && channel == null) {
            Thread.sleep(250)
            poll()
        }
        if (channel == null) throw IllegalStateException("Pairing timed out")
    }

    fun poll(): List<JSONObject> {
        val client = relay ?: return emptyList()
        val responses = mutableListOf<JSONObject>()
        for (message in client.poll()) {
            when (message.getString("kind")) {
                "pairing_ack" -> {
                    val payload = Crypto.verifyPairingAck(message, identity, agentId!!, pairingCode!!)
                    if (payload.getString("nonce") != helloNonce) throw IllegalArgumentException("Pairing nonce mismatch")
                    val (agentToPhone, phoneToAgent) = Crypto.derivePhoneChannelKeys(
                        identity.privateKey,
                        Crypto.b64decode(payload.getString("agent_public_key")),
                        agentId!!,
                        deviceId,
                        payload.getString("nonce"),
                    )
                    channel = SecureChannel(phoneToAgent, agentToPhone, deviceId, agentId!!)
                    saveChannel()
                    val complete = channel!!.seal(JSONObject().put("type", "pairing.complete").put("request_id", UUID.randomUUID().toString()))
                    client.send(complete)
                    saveChannel()
                    storage.delete("phone.pairing_code")
                }
                "secure" -> {
                    val current = channel ?: continue
                    val command = current.open(message)
                    saveChannel()
                    if (command.optString("type") == "response") responses.add(command)
                }
            }
        }
        return responses
    }

    fun sendCommand(command: JSONObject): String {
        val current = channel ?: throw IllegalStateException("Phone is not paired")
        val client = relay ?: throw IllegalStateException("Configure the relay first")
        val requestId = UUID.randomUUID().toString()
        val envelope = current.seal(JSONObject(command.toString()).put("request_id", requestId))
        client.send(envelope)
        saveChannel()
        return requestId
    }

    fun request(command: JSONObject, timeoutMillis: Long = 15000): JSONObject {
        val requestId = sendCommand(command)
        val deadline = System.currentTimeMillis() + timeoutMillis
        while (System.currentTimeMillis() < deadline) {
            val response = poll().firstOrNull { it.optString("request_id") == requestId }
            if (response != null) return response
            Thread.sleep(250)
        }
        throw IllegalStateException("Command timed out: $requestId")
    }
}
