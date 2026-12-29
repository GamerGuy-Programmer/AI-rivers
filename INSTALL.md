# Easy installation

## Windows 11

1. Install Python 3.11 or newer if it is not already installed.
2. Double-click `INSTALL_WINDOWS.bat`.
3. The script creates the app environment and opens the hub in your browser. Keep its window open while you use it.
4. Connect your ChatGPT or Claude plan, or add an API key, and start chatting. Setup also puts an **AI Rivers** shortcut on your desktop. Use it to open the hub later. Run `INSTALL_WINDOWS.bat` again after updating or moving the folder.

## Android 17 / One UI 9.0

1. Open the `android` folder in Android Studio.
2. Select **Build > Build APK(s)**, or run `gradle assembleDebug` in the `android` folder with JDK 17 and Gradle 9.9.3.
3. Copy `android/app/build/outputs/apk/debug/AIRivers-Android-Debug.apk` to the phone.
4. Open the APK and allow installation from this source when Android asks.

The APK is for Android only. `INSTALL_WINDOWS.bat` sets up the app from this repository on Windows 11; it does not create the standalone `AIRivers-Windows-Setup.exe` installer.
