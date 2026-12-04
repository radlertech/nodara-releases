# nodara-releases

Signed releases of the Nodara worker. This repository holds released programs, the public release
keys and the signing workflow. It does not hold the worker's source code.

**Nothing has been released yet.**

## What a signature means

Each release has `release-manifest.txt`, which lists the version, platform, source commit and the
SHA-256 of every file, and `release-manifest.txt.sig`, its signature. The Nodara installers and
updater refuse a download unless the signature matches a built-in public key (see `keys/`) and
every file they use matches the list.

A signature shows that a release passed this workflow with the owner's approval. It does not show
that the source code is safe, and it is not Windows code signing or Apple notarization.

## One-time setup (repository owner)

Do these in order. **Create the protected environment before adding the key to it.**

1. **Environment.** Settings → Environments → New environment, named `release-signing`:
   - **Required reviewers:** yourself. Leave **Prevent self-review** off, or you cannot approve your
     own runs.
   - Turn off **Allow administrators to bypass configured protection rules**.
   - **Deployment branches and tags:** Selected branches and tags, with only the branch `releases`.
2. **Public keys.** Commit `keys/primary.pub.pem` and `keys/backup.pub.pem`, the same keys built
   into the installers. Never commit a private key.
3. **Signing key** (environment secrets). Run these yourself, in your own terminal:

   ```sh
   gh secret set NODARA_RELEASE_SIGNING_KEY --repo radlertech/nodara-releases \
     --env release-signing < path/to/primary.key.pem
   gh secret set NODARA_RELEASE_SIGNING_PASSPHRASE --repo radlertech/nodara-releases \
     --env release-signing
   ```

   The second command asks for the passphrase. Only the primary key goes to GitHub. The backup
   private key stays off GitHub.
4. **Build token** (repository secret). Create a fine-grained personal access token that can reach
   only the source repository, with **Actions: Read-only** and an expiry date. Then run
   `gh secret set NODARA_BUILD_TOKEN --repo radlertech/nodara-releases` and paste it when asked.

Keep this repository's write access to yourself: anyone who can write here can change the signing
workflow.

## Signing a release

1. In the source repository, run the release build and note its run id. (The build workflow,
   `worker-release-build.yml`, is not written yet.) It must run from `uat` or `main` and upload one
   artifact named `unsigned-<platform>-<version>`.
2. Here: Actions → **Sign release** → Run workflow on `releases`, with the platform, version and
   run id.
3. The first job checks the environment and the build, and shows the **source commit** in its
   summary. **Review that commit, then approve.**
4. The second job signs and saves a **draft** prerelease. It does not replace an existing release or
   draft.
5. Publish it as a prerelease and test it. The updater skips prereleases, so testers point to the
   release directly. Mark it as a normal release only after the tests pass.

## Checking the tools

```sh
python3 -m unittest discover -s tests
```

`tools/release_manifest.py` is a copy of the file of the same name in the source repository. Update
it here deliberately; the workflow never fetches code from elsewhere.
