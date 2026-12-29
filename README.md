# AI Rivers

AI Rivers is a personal AI hub for Windows 11: one local app for chatting with OpenAI, Anthropic and Mistral models with your existing plan or an API key. It also includes an optional agent controller for Windows and Android. The desktop agent runs only allowlisted tasks after explicit approval. The Android app pairs with it, starts and stops tasks, selects a provider account per task, and views status and audit logs.

## Easiest installation

See [INSTALL.md](INSTALL.md) for the short installation steps. On Windows 11, double-click `INSTALL_WINDOWS.bat` after installing Python 3.11 or newer.

## Using the hub

Run `airivers` (the installer script starts it for you). It opens in your browser.

1. Connect an account. There are two ways:
   - **A plan you already pay for.** *Connect ChatGPT* uses OpenAI's Codex program and *Connect Claude Code* uses Anthropic's. The hub shows the install command if the program is missing, then opens its sign-in. Usage counts toward that plan's limits.
   - **An API key** from the provider's developer console (OpenAI, Anthropic or Mistral). The key is tested before it is saved. The provider bills API usage separately from any plan.
2. Pick an account and a model. The model list comes live from the provider.
3. Chat. Replies are formatted and stream in. You can stop, copy or regenerate them, switch model mid-conversation, and search or rename old chats.

Plan sign-in works by running the provider's unmodified program on this computer. The login stays inside that program: AI Rivers never sees or stores it. The programs run in an empty folder with command running turned off. Codex replies appear all at once instead of streaming. Mistral plans are not supported, so Mistral needs an API key.

Plan sign-in is meant for your own use with your own account. Anthropic does not let other apps offer Claude.ai login or route requests through users' plans, so check [its terms](https://code.claude.com/docs/en/legal-and-compliance) and OpenAI's before giving this app to other people.

The hub needs no relay or phone. It listens only on `127.0.0.1` and requires a random token that changes on every start, so open it through `airivers` rather than a bookmark. API keys are encrypted with DPAPI. Chats are saved as plain, unencrypted JSON in `%LOCALAPPDATA%\AIRivers\chats` and are sent to the provider you pick.

## Architecture

- `src/airivers/subscriptions.py`: runs Claude Code and Codex for plan accounts.
- `src/airivers/hub.py`, `src/airivers/chats.py`, `src/airivers/web/`: the local chat app, its saved conversations and its web page.
- `src/airivers/agent.py`: desktop agent orchestration, pairing, approvals, and remote commands.
- `src/airivers/crypto.py`: device pairing, ECDH key agreement, HKDF, and AES-GCM encrypted channels.
- `src/airivers/secure_storage.py`: Windows DPAPI-backed secret storage.
- `src/airivers/providers.py`: separate ChatGPT, Anthropic, and Mistral accounts. API keys and OAuth tokens are stored only in DPAPI.
- `src/airivers/tasks.py`: allowlisted local command and provider tasks.
- `src/airivers/relay.py`: outbound-only HTTPS relay client.
- `src/airivers/relay_server.py`: optional reference relay for a private network or overlay. It refuses public and wildcard bind addresses.
- `android/`: native Kotlin Android app with Android Keystore-backed storage and the same encrypted pairing protocol.
- `packaging/`: Windows PyInstaller and Inno Setup build files.

Provider credentials never enter the Android app. The phone can list provider account metadata and select an account for a task, but the desktop agent retains the secrets.

## Installable artifacts

- Android sideload APK: `AIRivers-Android-Debug.apk`.
- Windows one-click setup from a cloned repository: `INSTALL_WINDOWS.bat`.
- Windows standalone installer built on Windows: `AIRivers-Windows-Setup.exe`.

## Security model

- Pairing uses a one-time code, HMAC-authenticated hello and acknowledgement messages, ECDH P-256 key agreement, and HKDF-derived directional keys.
- Commands and responses use AES-256-GCM with per-message nonces, associated device IDs, and replay sequence checks.
- Channel state is persisted in OS secure storage after each message.
- Remote task start, task stop, and provider selection require desktop approval.
- Audit entries redact sensitive keys, bearer tokens, prompts, and known provider secrets.
- Relay clients require HTTPS. The optional relay requires TLS and only binds to loopback, private, or overlay addresses.
- No port forwarding, public listener, public URL, or publicly exposed sandbox resource is required.

## Desktop setup on Windows 11

1. Install Python 3.11 or newer and Git.
2. Create a virtual environment and install the project:

   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   python -m pip install -e .
   ```

3. Copy `config/tasks.example.json` to `%LOCALAPPDATA%\AIRivers\tasks.json` and edit the allowlisted tasks. Command tasks run only the exact argument array configured locally; the phone cannot supply arbitrary shell commands.
4. Configure the HTTPS relay and its bearer token:

   ```powershell
   airivers-agent configure-relay https://relay.example.private
   ```

   The token is prompted for securely and stored in DPAPI.
5. Add provider accounts without placing secrets in shell history:

   ```powershell
   airivers-agent provider add-api-key mistral personal --model <model-name>
   airivers-agent provider add-api-key openai work --model <model-name>
   airivers-agent provider add-api-key anthropic personal --model <model-name>
   ```

   Each command prompts for the API key. OAuth accounts can be added with `airivers-agent provider add-oauth` and provider-specific HTTPS authorization and token endpoints.
6. Start the agent:

   ```powershell
   airivers-agent run
   ```

7. Create a pairing code and enter it with the agent ID in the Android app:

   ```powershell
   airivers-agent pair
   ```

The Windows companion GUI can also be launched with `airivers-companion`.

## Android build and sideload

Open `android/` in Android Studio with the Android 17 SDK (API 37), or use Gradle 9.9.3 with JDK 17:

```bash
cd android
gradle assembleDebug
```

The debug APK is generated at `android/app/build/outputs/apk/debug/AIRivers-Android-Debug.apk`. Install it on the Android device with Android's normal unknown-apps sideloading flow. The release APK is generated as `android/app/build/outputs/apk/release/AIRivers-Android-Release.apk`; configure a release signing key in `android/app/build.gradle.kts` or through Android Studio before distributing it, and do not commit signing keys or keystores.

The app targets Android 17 with `minSdk 26`, `targetSdk 37`, and `compileSdk 37`. The upgraded toolchain uses Android Gradle plugin 9.6.0, Kotlin 2.5.0, Gradle 9.9.3, SDK Build Tools 37.0.0, and JDK 17.

## Windows installer build

On a Windows 11 machine with Python 3.11+ and Inno Setup 6.7.4 or newer installed:

```powershell
pwsh -File packaging/build_windows.ps1
```

The build installs PyInstaller 6.22.3 through the `windows` optional dependency. It builds the companion, agent, and optional relay executables and, when `ISCC.exe` is available, creates `dist\installer\AIRivers-Windows-Setup.exe` using `packaging/AIRiversInstaller.iss`.

## Optional private relay

Generate a private TLS certificate and run the reference relay only on a loopback, private, or overlay address:

```bash
airivers-relay --host 192.168.1.10 --port 8443 --cert relay-cert.pem --key relay-key.pem
```

The relay token is prompted for interactively. See `docs/relay-api.md` for the message format. Do not bind the relay to `0.0.0.0`, a public IP, or a public hostname.

## Tests

```bash
PYTHONPATH=src:tests python -m unittest discover -s tests -v
```

The tests cover the hub, provider streaming, pairing, encrypted round trips, tampering and replay rejection, approvals, provider-secret redaction, task execution, relay routing, and private-only relay bind validation. GitHub Actions runs the same test suite on Ubuntu.

## Sandbox verification limits

The Python core and tests were executed in a Linux sandbox with cryptography 51.0.1. An Android SDK, JDK, Gradle, Windows, PyInstaller, and Inno Setup are not available in that environment, so an APK or Windows installer binary was not built there. The repository includes the upgraded source projects and Windows build scripts needed to produce `AIRivers-Android-Debug.apk` and `AIRivers-Windows-Setup.exe` on the appropriate platforms.
