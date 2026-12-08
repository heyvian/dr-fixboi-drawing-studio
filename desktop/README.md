# Drawing Studio for Windows and macOS

Qt supplies the desktop window, menus, file dialogs, and print dialog. The drawing workspace shares the web version's layout, styles, artwork, tools, and export code. Both desktop builds bundle the Rhino, IFC, and glTF readers. Model and project files stay on the device.

The desktop window uses the Drawing Studio header for File, Help, and view controls. Choose **Help → Check for updates…** to check manually. Open remembers the last folder. Save displays the project's or export's file type in the system dialog. The operating system's Print shortcut opens the Print tab for a ready sheet. macOS also provides menus in its system menu bar.

## Build and verify

Use Python 3.12 and Node.js 24 on the target OS. Run these commands from the repository root in a Python virtual environment.

```sh
npm ci
python -m pip install -r desktop/requirements.txt
npm run build:web
python desktop/main.py
python desktop/build.py
```

The app bundle goes into `desktop/dist`. To build an installer, install Qt Installer Framework 4.7 and pass its binary directory to `python desktop/build.py --ifw-bin /path/to/bin`. The verification workflow installs the package, checks exports, benchmarks the renderer, and applies a patch update from a local repository. It saves a project in the web app, opens and saves it on Windows and macOS, and reopens it on the web. [Desktop verification workflow](../.github/workflows/desktop.yml)

App changes on `main` trigger releases. Shared workspace changes deploy to the web and build both desktop apps. Web-only download UI changes deploy the website. Desktop installers and update repositories publish after the Windows and macOS installation smoke tests pass. The workflow also reports the Rhino link, update, and project round-trip checks. The compiled Rhino plugin is published after its build passes.

The website publishes the installers under **Downloads** and hosts the desktop update repositories. The preview installers set up the update channel automatically. Installed previews check for new releases and offer to open the native updater.

Set `STUDIO_BENCH_MODEL` to a large `.3dm` path, then run `python desktop/test_run.py --app /path/to/app-executable --bench-out benchmark.json`. The default fixture is a 16-floor, 63,552-triangle Rhino model. It measures hidden-line removal, a section cut, and four floor drawings, and checks vector output against the JavaScript fallback. The default timing baseline is V2.8.0 at commit `ab42797`. Set `STUDIO_BENCH_REFERENCE` to a revision with the compiled renderer to compare that revision's timing and exact vector output in the same run.

## Sign installers for public distribution

In **Settings → Environments**, create a GitHub environment named `desktop-release`. Limit deployments to branches you trust. Add credentials under the environment's **Secrets** and other configuration under **Variables**. The **Sign Drawing Studio desktop builds** workflow reads the names below. Keep certificates, passwords, and private keys out of Git and chat. [GitHub deployment environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)

### macOS

1. Enroll in the Apple Developer Program as an individual. On a Mac, go to **Keychain Access → Certificate Assistant → Request a Certificate From a Certificate Authority**. Enter your email and name, choose **Saved to disk**, and save the `.certSigningRequest`. [Apple Developer Program](https://developer.apple.com/programs/) · [Certificate signing requests](https://developer.apple.com/help/account/certificates/create-a-certificate-signing-request/)
2. In **Apple Developer → Certificates, Identifiers & Profiles → Certificates**, click **+** and choose **Developer ID Application**. Upload the request and download the `.cer`. Double-click it on the Mac that generated the request. Under **My Certificates**, confirm that the certificate expands to show its private key. Export that identity as a password-protected `.p12`. [Developer ID certificates](https://developer.apple.com/help/account/certificates/create-developer-id-certificates/)
3. Copy your Team ID from Apple Developer **Membership details**. With two-factor authentication enabled, open your Apple Account and go to **Sign-In and Security → App-Specific Passwords**. Generate a password for notarization. [Apple Team ID](https://developer.apple.com/help/account/manage-your-team/locate-your-team-id/) · [App-specific passwords](https://support.apple.com/en-us/102654)
4. In the GitHub environment, add `APPLE_CERTIFICATE_P12_BASE64` with the base64-encoded `.p12`. On the Mac, `base64 -i /path/to/certificate.p12 | tr -d '\n' | pbcopy` puts the value on your clipboard for pasting into GitHub. Add `APPLE_CERTIFICATE_PASSWORD`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, and `APPLE_TEAM_ID` as secrets. Add `STUDIO_MACOS_UPDATE_URL` as a variable with the HTTPS directory for the macOS `Updates.xml`.
5. Run the signing workflow from a trusted release revision. It signs the app and installer, submits both for Apple notarization, and staples the tickets. The installer is an `.app` bundle and uses the same Developer ID Application certificate. [Apple notarization](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution) · [Signing workflow](../.github/workflows/desktop-release.yml)

### Windows

1. Use an active Azure subscription. Under **Subscriptions → Resource providers**, register `Microsoft.CodeSigning`. Create an **Artifact Signing account** in a supported region, complete **Public Trust** identity validation as an individual if eligible, and create a **Public Trust** certificate profile. Copy the endpoint, account name, and profile name. [Microsoft Artifact Signing quickstart](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart)
2. In **Microsoft Entra ID → App registrations**, create an app for the workflow. Under **Certificates & secrets → Federated credentials**, choose the GitHub Actions scenario. Enter the repository owner and name, select the **Environment** entity type, and enter `desktop-release`. The subject for this repository is `repo:heyvian/dr-fixboi-drawing-studio:environment:desktop-release`. Use the audience `api://AzureADTokenExchange`. In the certificate profile's **Access control (IAM)**, grant the Entra app **Artifact Signing Certificate Profile Signer**. [GitHub OIDC for Azure](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-azure) · [Microsoft signing roles](https://learn.microsoft.com/en-us/azure/artifact-signing/concept-resources-roles)
3. Add the environment variables `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `ARTIFACT_SIGNING_ENDPOINT`, `ARTIFACT_SIGNING_ACCOUNT`, `ARTIFACT_SIGNING_PROFILE`, and `STUDIO_WINDOWS_UPDATE_URL`. The signing identity uses OIDC. The update URL is the HTTPS directory for the Windows `Updates.xml`.
4. Run the signing workflow from a trusted release revision. It signs and timestamps the executable before packaging, then signs and verifies the installer. If Artifact Signing is unavailable, a publicly trusted code-signing certificate and SignTool are another option. Sign the executable before packaging and the installer afterward. A hardware-backed key can stay on your Windows computer. [Microsoft SignTool](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool) · [Signing workflow](../.github/workflows/desktop-release.yml)

Upload each platform's `updates/` contents to its configured HTTPS directory. Upload the packages first and `Updates.xml` last. The installed app checks periodically. **Close and Update** closes Drawing Studio, opens the native maintenance tool, and reopens Drawing Studio after a successful installation.
