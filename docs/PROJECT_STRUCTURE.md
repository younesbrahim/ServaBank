# Project structure

```text
app/
  api/             FastAPI route modules and API contracts
  integrations/    Provider-neutral integration adapters
  migrations/      Ordered database migrations
  repositories/    Persistence abstractions
  schemas/         Shared schemas
  security/        Authentication and security helpers
  services/        Business workflows and domain services
  workers/         Background worker code
  static/          Built web application assets
frontend/
  public/          Public assets and branding
  src/             React application source
scripts/           Setup, database, backup, restore and operator utilities
deploy/            Nginx and PostgreSQL recovery configuration
docs/              Architecture, operator guides, database and UML documentation
```

## Ownership rules

- HTTP routing and request validation belong in `app/api/`.
- Business rules belong in `app/services/`, not in React components.
- Database-specific access belongs in `app/repositories/` or the database adapter.
- Schema changes must be delivered as ordered migrations in `app/migrations/versions/`.
- Secrets and operational data must remain outside source control.
- PlantUML source files in `docs/uml/` are editable architecture documentation.
