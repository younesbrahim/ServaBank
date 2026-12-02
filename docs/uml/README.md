# SEREVA BANK UML diagrams

This folder contains editable PlantUML sources for the current web-only SEREVA BANK 1.0.0 architecture. The four numbered diagrams are the concise, recommended overview set:

1. `01-system-context-and-use-cases.puml` — actors and user capabilities.
2. `02-component-deployment.puml` — React, FastAPI, PostgreSQL, optional collections worker and integration boundaries.
3. `03-transfer-approval-sequence.puml` — transfer request, validation, maker-checker review and atomic ledger posting.
4. `04-core-domain-model.puml` — core banking entities and relationships.

Additional detailed diagrams in this folder cover the role-specific use cases, Advantage lifecycle, customer operations and database ERDs. `.puml` files are the editable source of truth. The ERDs describe the schema produced by the application bootstrap and ordered migrations; the conceptual class diagram is not a substitute for the full ERD.

Render diagrams with Java and PlantUML:

```bash
java -jar plantuml.jar -tsvg docs/uml/*.puml
```

The diagrams describe a simulator. They do not imply real payment rails, card-network connectivity or regulatory certification.
