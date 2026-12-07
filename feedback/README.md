# Drawing Studio feedback

The shared **Send feedback** form works in the web workspace and in the Windows and macOS apps. It sends a public GitHub issue with the description, up to four screenshots, and the selected scope. Bug reports show the diagnostics they include before submission. These are the app version, platform, runtime, workspace, model format, viewport, and recent failed operation names.

## Connect the GitHub repository

1. Create a GitHub OAuth App in **Settings → Developer settings → OAuth Apps**. Set the homepage and callback to the Drawing Studio site and enable **Device Flow**. Copy its client ID. The device flow authorizes the reporter's identity with the `read:user` scope. [GitHub device flow](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps#device-flow)
2. Create a fine-grained GitHub token limited to the Drawing Studio repository with **Issues: Read and write**. The relay uses it to create issues. The repository already has the `bug` and `enhancement` labels. [Fine-grained token setup](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token)
3. In a Cloudflare account, enable R2 and create the `drawing-studio-feedback-screenshots` bucket. Keep the bucket private. The Worker serves the individual public image links attached to issues. Check `GITHUB_REPOSITORY` and `ALLOWED_ORIGINS` in `wrangler.jsonc` if the repository or web domain changes. [Cloudflare R2 setup](https://developers.cloudflare.com/r2/get-started/)
4. Deploy the Worker from the `feedback/` directory with `npx wrangler@4.171.1 deploy`. Configure `GITHUB_DEVICE_CLIENT_ID` as a Worker variable, or add it using `wrangler secret put GITHUB_DEVICE_CLIENT_ID`. Set `GITHUB_ISSUES_TOKEN` and `FEEDBACK_SESSION_SECRET` using `wrangler secret put`. Generate the session secret with `openssl rand -hex 32`. Store these values in Cloudflare's secret settings. [Worker secrets](https://developers.cloudflare.com/workers/configuration/secrets/)
5. Add `STUDIO_FEEDBACK_URL` to **Repository Settings → Secrets and variables → Actions → Variables**. Use the deployed Worker's HTTPS origin. The Pages build and signed desktop build read that variable. For a manual build, set it in the environment before running `npm run build:web` or `python desktop/build.py`.

## Approve work in GitHub

Create the `approve-work` label in **Issues → Labels** and add an `OPENAI_API_KEY` Actions secret. In **Settings → Actions → General → Workflow permissions**, allow GitHub Actions to create pull requests. Apply `approve-work` to an open bug or enhancement issue to authorize a Codex run. The workflow checks that the repository owner applied the label, takes a snapshot of the issue, runs Codex and the tests, and opens a draft pull request for review. Remove the label before publication to cancel the proposal. GitHub keeps the run and draft changes linked to the issue. [Workflow source](../.github/workflows/codex-feedback.yml) · [GitHub Actions permissions](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository#preventing-github-actions-from-creating-or-approving-pull-requests)

## Private token estimates

The feedback form and public issue show the reported scope. A private GitHub Project owned by the repository owner can show the associated estimate alongside the issue. Set the repository variable `STUDIO_TRIAGE_PROJECT_ID` to the Project v2 node ID and set the Actions secret `STUDIO_TRIAGE_PROJECT_TOKEN` to a token with write access to that private project. The workflow creates the **Codex estimate** text field if required and adds incoming feedback to the project. Keep the project private and grant access only to intended readers.

## Test with simulated GitHub responses

Run `node --test tests/feedback-worker.test.mjs`. For an integration check, start `node tests/feedback-fixture.mjs` and serve a build with `STUDIO_FEEDBACK_URL=http://127.0.0.1:3418` and `STUDIO_PORT=3419`. Run `APP_URL=http://127.0.0.1:3419/ node tests/feedback-ui.cjs` for the web app or `python desktop/test_run.py --feedback` for the Qt app. The fixture creates test issues and screenshots in memory.
