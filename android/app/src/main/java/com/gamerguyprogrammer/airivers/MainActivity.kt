package com.gamerguyprogrammer.airivers

import android.app.Activity
import android.os.Bundle
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import java.util.concurrent.Executors

class MainActivity : Activity() {
    private lateinit var controller: PhoneController
    private val executor = Executors.newSingleThreadExecutor()
    private lateinit var output: TextView
    private lateinit var relayUrl: EditText
    private lateinit var relayToken: EditText
    private lateinit var agentId: EditText
    private lateinit var pairingCode: EditText
    private lateinit var taskId: EditText
    private lateinit var providerAccount: EditText
    private lateinit var prompt: EditText

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        controller = PhoneController(SecureStorage(this))
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 24, 24, 24)
        }
        relayUrl = field(container, "Relay HTTPS URL", SecureStorage(this).getText("relay.url") ?: "")
        relayToken = field(container, "Relay bearer token (write-only)", "")
        relayToken.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        agentId = field(container, "Agent ID", controller.agentId ?: "")
        pairingCode = field(container, "Pairing code", "")
        taskId = field(container, "Task template ID", "")
        providerAccount = field(container, "Provider account ID (optional)", "")
        prompt = field(container, "Prompt / stdin", "")
        button(container, "Save relay") { configureRelay() }
        button(container, "Pair phone") { pair() }
        button(container, "Status") { command(JSONObject().put("type", "status.get")) }
        button(container, "Providers") { command(JSONObject().put("type", "provider.list")) }
        button(container, "Select provider") { selectProvider() }
        button(container, "Start task") { startTask() }
        button(container, "Stop task") { stopTask() }
        button(container, "Logs") { command(JSONObject().put("type", "logs.get")) }
        output = TextView(this).apply { text = "Device: ${controller.deviceId}\n" }
        container.addView(output)
        setContentView(ScrollView(this).apply { addView(container) })
    }

    private fun field(parent: LinearLayout, hint: String, value: String): EditText = EditText(this).apply {
        this.hint = hint
        setText(value)
        parent.addView(this)
    }

    private fun button(parent: LinearLayout, label: String, action: () -> Unit) {
        parent.addView(Button(this).apply {
            text = label
            setOnClickListener { action() }
        })
    }

    private fun runAsync(action: () -> String) {
        executor.execute {
            val message = try { action() } catch (error: Exception) { "Error: ${error.message}" }
            runOnUiThread { output.append(message + "\n") }
        }
    }

    private fun configureRelay() = runAsync {
        controller.configureRelay(relayUrl.text.toString(), relayToken.text.toString())
        relayToken.setText("")
        "Relay configured"
    }

    private fun pair() = runAsync {
        controller.pair(pairingCode.text.toString(), agentId.text.toString())
        "Pairing hello sent"
    }

    private fun command(command: JSONObject) = runAsync {
        controller.request(command).toString()
    }

    private fun selectProvider() = runAsync {
        val account = providerAccount.text.toString()
        controller.request(JSONObject().put("type", "provider.select").put("account_id", account)).toString()
    }

    private fun startTask() = runAsync {
        val command = JSONObject()
            .put("type", "task.start")
            .put("template_id", taskId.text.toString())
            .put("prompt", prompt.text.toString())
        if (providerAccount.text.isNotBlank()) command.put("provider_account_id", providerAccount.text.toString())
        controller.request(command).toString()
    }

    private fun stopTask() = runAsync {
        controller.request(JSONObject().put("type", "task.stop").put("task_id", taskId.text.toString())).toString()
    }

    override fun onDestroy() {
        executor.shutdownNow()
        super.onDestroy()
    }
}
