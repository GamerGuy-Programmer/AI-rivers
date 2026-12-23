package com.gamerguyprogrammer.airivers

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

class RelayClient(private val baseUrl: String, private val token: String, private val deviceId: String) {
    init {
        if (!baseUrl.startsWith("https://") || baseUrl.contains("@")) {
            throw IllegalArgumentException("Relay URL must use HTTPS without embedded credentials")
        }
    }

    private fun request(method: String, path: String, body: JSONObject? = null): JSONObject {
        val connection = URL(baseUrl.trimEnd('/') + path).openConnection() as HttpURLConnection
        connection.requestMethod = method
        connection.connectTimeout = 15000
        connection.readTimeout = 15000
        connection.setRequestProperty("Authorization", "Bearer $token")
        connection.setRequestProperty("X-Device-ID", deviceId)
        connection.setRequestProperty("Accept", "application/json")
        if (body != null) {
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json")
            connection.outputStream.use { it.write(body.toString().toByteArray()) }
        }
        val status = connection.responseCode
        val stream = if (status >= 400) connection.errorStream else connection.inputStream
        val response = stream.bufferedReader().use { it.readText() }
        connection.disconnect()
        if (status >= 400) throw IllegalStateException("Relay request failed with status $status")
        return if (response.isBlank()) JSONObject() else JSONObject(response)
    }

    fun send(envelope: JSONObject) {
        val recipient = envelope.getString("recipient")
        request("POST", "/v1/messages", JSONObject().put("recipient", recipient).put("message", envelope))
    }

    fun poll(): List<JSONObject> {
        val encoded = URLEncoder.encode(deviceId, "UTF-8")
        val response = request("GET", "/v1/messages?device_id=$encoded")
        val array = response.getJSONArray("messages")
        return (0 until array.length()).map { array.getJSONObject(it) }
    }
}
