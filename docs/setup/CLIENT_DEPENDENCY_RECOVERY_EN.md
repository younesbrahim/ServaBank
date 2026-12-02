# Web frontend dependency recovery and lockfile generation

The React web client is the only browser client and uses the npm project in `frontend/`. A committed `frontend/package-lock.json` is required for a reproducible release build. A lockfile generated only in CI is useful evidence for that run, but does not freeze future release installs.

## Prepare and validate

Run from the repository root in PowerShell:

```powershell
.\scripts\prepare-client-dependencies.ps1
```

The helper validates `frontend/package.json`, generates a lockfile, checks that its root package name/version/dependency declarations match the manifest, runs `npm ci`, audits the resolved dependency tree, then runs the TypeScript check and Vite production build.

For a restricted audit environment, `-SkipAudit` skips only the npm vulnerability query. `-SkipBuild` skips the production build and must not be used as release evidence. Do not use `--force` or `--legacy-peer-deps` to silence dependency conflicts.

## Review and commit

```powershell
git status --short
git diff -- frontend/package-lock.json
```

Review resolved versions, then commit the lockfile. Never commit `.env`, local credentials, `node_modules` or generated signing files. CI runs `npm ci` from the checked-in lockfile when available.
