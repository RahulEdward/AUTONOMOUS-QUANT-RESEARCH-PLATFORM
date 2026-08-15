# Secrets

Nothing in this directory is committed. `.gitignore` excludes every file here
except this README.

## Why the directory exists at all

Container runtimes and orchestrators mount secrets as files. Having a
conventional location means the mount target is the same on a laptop, in Docker
Compose and in a scheduler, so the configuration that references a secret does
not change between them.

## How secrets are referenced

Configuration files never contain secret values. They contain references,
resolved at load time by `aqrp.config.secrets.resolve_secret`:

| Reference form            | Resolution                                      |
| ------------------------- | ----------------------------------------------- |
| `env:AQRP_DATABASE_DSN`   | The named environment variable.                 |
| `file:config/secrets/db`  | The file's contents, trailing newline stripped.  |
| `literal:dev-password`    | The value inline. Rejected in production.        |

Example, in `config/local.yaml` or a profile overlay:

```yaml
database:
  backend: postgresql
  dsn: file:config/secrets/database_dsn
```

## Rules

1. **Never commit a secret**, including in an example, a test fixture or a
   comment. A secret that reached git history is compromised even after the
   commit is reverted; treat it as one and rotate it.
2. **Production uses `env:` or `file:` only.** `assert_no_literal_secrets`
   enforces this on the production start-up path.
3. **Resolved secrets are `SecretStr`.** Their `repr` is masked, which is what
   stops a value from reaching a log line through an error context or a debug
   dump. Call `.get_secret_value()` only at the point of use.
4. **Rotate by changing the source, not the code.** Nothing outside
   `aqrp.config` knows where a secret came from.

## Local development

Create the files this deployment needs, for example:

```bash
printf 'postgresql://aqrp:local@localhost:5432/aqrp' > config/secrets/database_dsn
```

Then reference them from `config/local.yaml`, which is also git-ignored.
