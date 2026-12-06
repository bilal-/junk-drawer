---
name: "strongbox"
description: "Back up and encrypt the keys, secrets, signing identities, private config, and persistent state that Git cannot recover. Discovers untracked secrets across stacks and linked worktrees without leaking values into LLM context, flags remote-only and Apple Keychain signing identities, builds a checksummed owner-only recovery folder, and seals it into an encrypted archive with age, gpg, or openssl. Use when backing up project secrets, preparing to switch laptops, or creating an encrypted recovery package."
---

# Strongbox

Gather the irreplaceable keys, credentials, private configuration, and local
state that Git cannot recover, verify them, and seal them into an encrypted
archive to store wherever you choose or carry to a new computer.

Accept multiple workspace roots and projects from any organization. Write
`Projects`, `Credentials`, `Computers`, and `Tools` directly under the
destination without an organization wrapper. Exclude Git repositories, source
snapshots, tracked documentation, dependencies, and rebuildable artifacts.

## Zero-leak rules (always enforced)

- **Never read or print secret values into chat, tool output, or logs.**
  Inspect filenames, paths, sizes, permissions, and key *names* only.
- **Never pass passphrases on CLI `argv` or in chat.** Use public-key
  encryption (`age -r <pubkey>`) so the agent never sees the decryption key, or
  have the user supply a `0600` passphrase file passed by file descriptor.
- **Never use `zip -e` (ZipCrypto).** It is broken by known-plaintext attacks
  (`bkcrack`) regardless of password length.
- **Never scrape a whole keychain, password manager, or browser session.**
  For Apple/macOS projects, identify only the specific project signing
  identities (`DEVELOPMENT_TEAM` / `security find-identity -v -p codesigning`
  names and fingerprints) and guide targeted `.p12` export interactively.
- **Never commit a backup or plaintext secrets into a source repository.**

## 1. Discover

Read applicable `AGENTS.md` / `CLAUDE.md` instructions. Run:

```sh
python3 <skill_dir>/scripts/strongbox.py inventory --root <path> --output <private-json>
```

`inventory` recursively finds Git repos (deduplicating linked worktrees),
non-Git projects, untracked local secret/config/signing files across all linked
worktrees (`.env*`, `.envrc`, `.dev.vars*`, `.p8`/`.p12`/`.pfx`/`.jks`/`.pem`/`.key`/`.age`/`.gpg`,
`*.tfvars`/`terraform.tfstate*`, `local.properties`, `key.properties`,
`*.local.xcconfig`, `.npmrc`, `.pypirc`, `.netrc`, `.clasprc.json`,
`.mcp.json`, `settings.local.json`, `kubeconfig`, local SQLite/DuckDB files,
and `.wrangler/state/v3`), `remote_secret_sources` (Cloudflare, Vercel,
Doppler, GitHub Actions, Fly, 1Password `op://`), and targeted `apple_signing`
Keychain identity names on macOS.

For repeated runs, maintain a `0600` private JSON profile outside Git using
[references/profile.md](references/profile.md). Profiles hold paths,
descriptions, and restore notes—never secret values.

## 2. Assemble & verify

Build a new dated destination for each refresh (or `--extend` an explicitly
selected verified package):

```sh
python3 <skill_dir>/scripts/strongbox.py build --profile <private-json> --destination <path>
```

- Uses SQLite's online backup API (with safe closed-WAL fallback) for `.sqlite`/`.db`
  files, enforces `0700`/`0600` owner-only permissions, writes per-folder
  `README.txt`, `MANIFEST.json`, `SHA256SUMS.txt`, and embeds standalone
  `Tools/verify-backup.py`.
- A names-only provider inventory or an empty credential folder is **not** a
  backup of secret values; list remote-only and unexported Keychain/portal
  items honestly in `MISSING-ASSETS.md`.
- Run `python3 <destination>/Tools/verify-backup.py` from another working
  directory to confirm every checksum.

## 3. Seal (encrypt) & verify archive

Stream the verified package directly into an encrypted archive (zero
intermediate plaintext `.tar.gz` written to disk):

- **Preferred — `age` public-key mode** (unattended, agent never sees the private key):
  ```sh
  python3 <skill_dir>/scripts/strongbox.py seal \
    --destination <pkg-dir> --output <backup.tar.gz.age> \
    --recipient "age1..." [--remove-plaintext]
  ```
  *(Accepts `age1...` or SSH public keys like `~/.ssh/id_ed25519.pub` via `--recipients-file`.)*
- **Fallbacks:** `--method gpg` (`--gpg-recipient` or `--passphrase-file <0600>`)
  or `--method openssl` (`--passphrase-file <0600>`, pinned AES-256-CBC +
  PBKDF2 600,000 iterations + SHA-256 via FD—compatible with macOS LibreSSL and
  Linux OpenSSL 3).
- `seal` verifies the package first, writes atomically (`0600`) with an outer
  `<archive>.sha256` sidecar, checks `age-encryption.org/v1` header magic, and
  removes the plaintext folder only when `--remove-plaintext` is passed and
  outer verification succeeds.
- Verify the encrypted archive anytime:
  ```sh
  python3 <skill_dir>/scripts/strongbox.py verify-encrypted --archive <archive> [--deep --identity <age-key>]
  ```

## 4. Deliver

Report the destination/archive path, SHA-256, covered projects, verification
status, and material gaps (remote-only secrets, Apple Keychain/portal items).
Remind the user to keep at least one encrypted copy off this computer, keep the
decryption key/passphrase separate from the archive, and verify any copy before
deleting the original. This skill runs only when invoked.
