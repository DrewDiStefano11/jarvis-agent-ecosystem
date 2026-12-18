# Hosted Resources on Render

The hosted entry point serves the existing Jarvis Resources screen at `/models`. The Render build enables `JARVIS_RESOURCES_HOSTED=1` and selects the same-origin API under `/api/resources/model-configuration/`. Vercel showcase builds continue to use sample data. The native endpoint retains its loopback and origin requirements.

## Deployment

Deploy an exact reviewed commit from the benchmark branch using **Manual Deploy → Deploy a specific commit** on the existing Free Render service. The Dockerfile name is retained because the service already selects that path. Keep auto-deploy off. The build runs the same Jarvis Resources page and mounts the shared provider and Groq handlers through an explicit route allowlist. The native control plane is absent from the hosted route set.

Set a high-entropy operator token in Render's secret environment using `JARVIS_RESOURCES_OPERATOR`. The deployment accepts the existing `JARVIS_LAB_OPERATOR` secret if the new name is absent. The token stays in the browser's current page memory. Share it only with the benchmark operator. A missing or malformed token prevents the deployment from starting. The deployment ignores the former service's database and encryption secrets, so the previous deployment can be restored through Render rollback without a database migration.

Open **Jarvis Resources → Resources sign-in**, enter the operator token, and confirm that the profiles panel loads. Save the provider key through the existing password input. Use the same form to replace it or select **Remove stored credential** to clear the row. This mode accepts disabled provider profiles only. Use the existing catalog check for integrations that support it. Groq verification and explicit approval of the exact request still gate inference. The historic Free-plan evidence does not authorize a call.

## Temporary data

The instance uses an isolated temporary SQLite database and a randomly generated AES-GCM key held only in the server process. Ciphertext is bound to the provider integration and profile name. The session expires after eight hours, at which point the server drops the decryption key and refuses further provider requests. Sign out drops browser access. To remove a provider credential before expiry, clear the saved credential in Resources. Redeploying discards the instance's temporary database and its encryption key. Export benchmark results before a restart, idle spin-down, or expiry. The permanent host continues to use DPAPI.

Check public routing and anonymous denial before signing in. An authenticated profiles request should return the existing provider list, and **Refresh benchmark results** should return planned or recorded tests from the same process. Do not use a provider key or approve inference just to verify these endpoints.
