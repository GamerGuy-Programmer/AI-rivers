package com.gamerguyprogrammer.airivers

import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.PublicKey
import java.security.SecureRandom
import java.security.spec.ECGenParameterSpec
import java.security.spec.PKCS8EncodedKeySpec
import java.security.spec.X509EncodedKeySpec
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

data class IdentityKeys(val deviceId: String, val privateKey: ByteArray, val publicKey: ByteArray)

object Crypto {
    internal val random = SecureRandom()

    fun b64encode(value: ByteArray): String =
        Base64.encodeToString(value, Base64.URL_SAFE or Base64.NO_PADDING)

    fun b64decode(value: String): ByteArray =
        Base64.decode(value, Base64.URL_SAFE or Base64.NO_PADDING)

    fun canonicalJson(value: Any?): String = when (value) {
        null -> "null"
        is String -> JSONObject.quote(value)
        is Boolean, is Int, is Long -> value.toString()
        is Double, is Float -> value.toString()
        is Map<*, *> -> value.entries.sortedBy { it.key.toString() }.joinToString(",", "{", "}") {
            JSONObject.quote(it.key.toString()) + ":" + canonicalJson(it.value)
        }
        is List<*> -> value.joinToString(",", "[", "]") { canonicalJson(it) }
        is JSONArray -> (0 until value.length()).joinToString(",", "[", "]") { canonicalJson(value.get(it)) }
        is JSONObject -> {
            val keys = value.keys()
            val map = linkedMapOf<String, Any?>()
            while (keys.hasNext()) {
                val key = keys.next()
                map[key] = value.get(key)
            }
            canonicalJson(map)
        }
        else -> JSONObject.quote(value.toString())
    }

    fun newDeviceId(prefix: String): String = "$prefix-${b64encode(ByteArray(18).also(random::nextBytes))}"

    fun generateIdentity(prefix: String): IdentityKeys {
        val generator = KeyPairGenerator.getInstance("EC")
        generator.initialize(ECGenParameterSpec("secp256r1"))
        val pair = generator.generateKeyPair()
        return IdentityKeys(newDeviceId(prefix), pair.private.encoded, pair.public.encoded)
    }

    fun loadPrivateKey(value: ByteArray): PrivateKey =
        KeyFactory.getInstance("EC").generatePrivate(PKCS8EncodedKeySpec(value))

    fun loadPublicKey(value: ByteArray): PublicKey =
        KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(value))

    private fun hkdf(ikm: ByteArray, salt: ByteArray, info: ByteArray, length: Int = 32): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(salt, "HmacSHA256"))
        val prk = mac.doFinal(ikm)
        val output = java.io.ByteArrayOutputStream()
        var previous = ByteArray(0)
        var counter = 1
        while (output.size() < length) {
            mac.init(SecretKeySpec(prk, "HmacSHA256"))
            mac.update(previous)
            mac.update(info)
            mac.update(counter.toByte())
            previous = mac.doFinal()
            output.write(previous)
            counter++
        }
        return output.toByteArray().copyOf(length)
    }

    fun derivePairingKey(code: String, agentId: String, phoneId: String): ByteArray {
        val salt = MessageDigest.getInstance("SHA-256").digest("$agentId|$phoneId".toByteArray())
        return hkdf(code.toByteArray(), salt, "airivers-pairing-v1".toByteArray())
    }

    fun pairingMac(key: ByteArray, message: ByteArray): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key, "HmacSHA256"))
        return b64encode(mac.doFinal(message))
    }

    fun makePairingHello(phone: IdentityKeys, agentId: String, code: String): JSONObject {
        val payload = linkedMapOf<String, Any?>(
            "phone_id" to phone.deviceId,
            "agent_id" to agentId,
            "phone_public_key" to b64encode(phone.publicKey),
            "nonce" to b64encode(ByteArray(16).also(random::nextBytes)),
            "timestamp" to (System.currentTimeMillis() / 1000).toInt(),
        )
        val key = derivePairingKey(code, agentId, phone.deviceId)
        return JSONObject()
            .put("v", 1)
            .put("kind", "pairing_hello")
            .put("sender", phone.deviceId)
            .put("recipient", agentId)
            .put("payload", JSONObject(payload))
            .put("mac", pairingMac(key, canonicalJson(payload).toByteArray()))
    }

    fun verifyPairingAck(message: JSONObject, phone: IdentityKeys, agentId: String, code: String): JSONObject {
        if (message.getString("kind") != "pairing_ack" || message.getString("sender") != agentId) {
            throw IllegalArgumentException("Invalid pairing acknowledgement")
        }
        if (message.getString("recipient") != phone.deviceId) {
            throw IllegalArgumentException("Invalid pairing recipient")
        }
        val payload = message.getJSONObject("payload")
        if (payload.getString("phone_id") != phone.deviceId || payload.getString("agent_id") != agentId) {
            throw IllegalArgumentException("Invalid pairing acknowledgement payload")
        }
        val timestamp = payload.getLong("timestamp")
        if (kotlin.math.abs(System.currentTimeMillis() / 1000 - timestamp) > 300) {
            throw IllegalArgumentException("Pairing acknowledgement expired")
        }
        val key = derivePairingKey(code, agentId, phone.deviceId)
        val expected = pairingMac(key, canonicalJson(payload).toByteArray())
        if (!constantTimeEquals(expected, message.getString("mac"))) {
            throw IllegalArgumentException("Pairing acknowledgement authentication failed")
        }
        loadPublicKey(b64decode(payload.getString("agent_public_key")))
        return payload
    }

    private fun constantTimeEquals(first: String, second: String): Boolean {
        val a = first.toByteArray()
        val b = second.toByteArray()
        if (a.size != b.size) return false
        var result = 0
        for (index in a.indices) result = result or (a[index].toInt() xor b[index].toInt())
        return result == 0
    }

    fun derivePhoneChannelKeys(
        phonePrivateKey: ByteArray,
        agentPublicKey: ByteArray,
        agentId: String,
        phoneId: String,
        nonce: String,
    ): Pair<ByteArray, ByteArray> {
        val agreement = javax.crypto.KeyAgreement.getInstance("ECDH")
        agreement.init(loadPrivateKey(phonePrivateKey))
        agreement.doPhase(loadPublicKey(agentPublicKey), true)
        val shared = agreement.generateSecret()
        val salt = MessageDigest.getInstance("SHA-256").digest("$agentId|$phoneId|$nonce".toByteArray())
        val agentToPhone = hkdf(shared, salt, "airivers-agent-to-phone-v1".toByteArray())
        val phoneToAgent = hkdf(shared, salt, "airivers-phone-to-agent-v1".toByteArray())
        return agentToPhone to phoneToAgent
    }
}

class SecureChannel(
    private val sendKey: ByteArray,
    private val receiveKey: ByteArray,
    private val deviceId: String,
    private val peerId: String,
) {
    init {
        require(sendKey.size == 32 && receiveKey.size == 32) { "Channel keys must be 32 bytes" }
    }

    var sequence: Int = 1
        internal set
    var lastReceived: Int = 0
        internal set

    fun seal(command: JSONObject): JSONObject {
        val current = sequence++
        val nonce = ByteArray(12).also { Crypto.random.nextBytes(it) }
        val plaintext = JSONObject().put("sequence", current).put("command", command).toString().toByteArray()
        val associated = Crypto.canonicalJson(mapOf(
            "sender" to deviceId,
            "recipient" to peerId,
            "sequence" to current,
        )).toByteArray()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(sendKey, "AES"), GCMParameterSpec(128, nonce))
        cipher.updateAAD(associated)
        val ciphertext = cipher.doFinal(plaintext)
        return JSONObject()
            .put("v", 1)
            .put("kind", "secure")
            .put("sender", deviceId)
            .put("recipient", peerId)
            .put("sequence", current)
            .put("nonce", Crypto.b64encode(nonce))
            .put("ciphertext", Crypto.b64encode(ciphertext))
    }

    fun open(message: JSONObject): JSONObject {
        if (message.getString("kind") != "secure" || message.getString("sender") != peerId) {
            throw IllegalArgumentException("Invalid secure message sender")
        }
        if (message.getString("recipient") != deviceId) {
            throw IllegalArgumentException("Invalid secure message recipient")
        }
        val current = message.getInt("sequence")
        if (current <= lastReceived) throw IllegalArgumentException("Replayed secure message")
        val associated = Crypto.canonicalJson(mapOf(
            "sender" to peerId,
            "recipient" to deviceId,
            "sequence" to current,
        )).toByteArray()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(receiveKey, "AES"), GCMParameterSpec(128, Crypto.b64decode(message.getString("nonce"))))
        cipher.updateAAD(associated)
        val plaintext = cipher.doFinal(Crypto.b64decode(message.getString("ciphertext")))
        val payload = JSONObject(String(plaintext, Charsets.UTF_8))
        if (payload.getInt("sequence") != current) throw IllegalArgumentException("Invalid secure message payload")
        lastReceived = current
        return payload.getJSONObject("command")
    }

    fun exportState(): JSONObject = JSONObject()
        .put("send_key", Crypto.b64encode(sendKey))
        .put("receive_key", Crypto.b64encode(receiveKey))
        .put("device_id", deviceId)
        .put("peer_id", peerId)
        .put("sequence", sequence)
        .put("last_received", lastReceived)

    companion object {
        fun importState(state: JSONObject): SecureChannel {
            val channel = SecureChannel(
                Crypto.b64decode(state.getString("send_key")),
                Crypto.b64decode(state.getString("receive_key")),
                state.getString("device_id"),
                state.getString("peer_id"),
            )
            channel.sequence = state.getInt("sequence")
            channel.lastReceived = state.getInt("last_received")
            return channel
        }
    }
}
