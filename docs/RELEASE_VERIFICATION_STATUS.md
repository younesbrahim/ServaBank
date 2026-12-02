# Release verification status — SEREVA BANK 1.0.0

This archive is a cleaned source snapshot based on the latest available full web application package, including the customer My Cards auto-list/search work. Python syntax compilation and archive integrity were checked when preparing this package.

## What was checked
- Python source syntax compilation (`compileall`) — performed during packaging.
- Source archive contents — checked for accidental Python bytecode/cache folders and local secret/database files.
- ZIP integrity — checked after packaging.

## What was not verified here
- Docker/PostgreSQL end-to-end startup on a real Windows machine.
- Full browser acceptance testing.
- Frontend TypeScript/Vite production build: dependencies are not bundled in this source archive, and no `node_modules` directory is included. Run `npm install` (or use a reviewed lockfile if one is later added) and `npm run build` in `frontend/`.
- A complete automated pytest suite: this source snapshot does not contain a `tests/` directory or `requirements-dev.txt`.

Therefore this is a cleaned GitHub-ready source snapshot, **not a claim of a fully runtime-tested or production-certified banking system**. Follow `README.md` and `docs/setup/QUICK_START_WINDOWS.md`. Never use it to hold real customer funds.
