# Mac release notarization

Build, test, and sign the app on your Mac. GitHub Actions notarizes and publishes the signed package to the exact source tag. Keep the Developer ID private key on your Mac.

## One-time setup in each app repository

Open **Settings → Environments → macos-notarization**. Under **Environment secrets**, add both values directly in GitHub.

| Secret | Value |
| --- | --- |
| `MACOS_NOTARY_APPLE_ID` | The Apple Account email you use for notarization |
| `MACOS_NOTARY_PASSWORD` | An Apple app-specific password for notarization |

The environment allows the `main` branch. [Apple app-specific passwords](https://support.apple.com/en-us/102654)

## Release a Mac build

1. Push the version tag from the commit you built and tested. The staging helper selects the highest `vMAJOR.MINOR.PATCH` Git tag by default. Use `--tag v1.2.3-beta.1` for an explicit prerelease. A numeric tag may already have a GitHub prerelease, and the workflow preserves its existing channel.
2. From your app checkout, run the shared staging script from an up-to-date ATIV checkout. Supply the tested, Developer ID–signed ZIP or DMG. For StatStream, add `--bundle-id` with the exact app bundle identifier. You can add `--dry-run` to check the package, tag and GitHub access before staging.

   ```sh
   python3 /path/to/ATIV/script/macos_release_ci/stage.py /path/to/signed-package.zip
   ```

3. Open **Actions → Release a locally signed Mac app** to follow the run. GitHub holds the uploaded candidate in an unpublished intake draft. After Apple accepts it, Actions staples the finished package, verifies the signature and ticket with Gatekeeper, and attaches the package and `.sha256` file to the tagged release. It creates the release if needed. The published link appears in the workflow log. If Apple rejects the submission, the intake remains a draft and the public upload stops.

The staging command needs GitHub CLI signed in as the repository owner. Package preparation still depends on each app’s signing and packaging commands. An app that currently couples signing with notarization needs a local Developer ID–signed candidate before this workflow can take over. Leave candidate drafts unpublished. The workflow preserves existing download files, release notes, release channels, and updater feeds.
