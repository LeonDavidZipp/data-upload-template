# data-upload-template

A FastAPI backend for uploading data files. Users sign in through Keycloak and work in organizations, whose projects hold the files. Clients upload directly to S3; the API checks each file's size, SHA-256 hash and content before registering it.

## Getting started

You need [pixi](https://pixi.sh) and Docker.

```bash
pixi run run
```

This builds and starts the whole stack:

| Service | Address | Sign-in |
|---|---|---|
| API documentation | http://localhost:8000/docs | |
| Keycloak | http://localhost:8080 | `admin` / `admin` |
| RustFS console (S3 storage) | http://localhost:9001 | `rustfsadmin` / `rustfsadmin` |

The Keycloak realm comes with two test users, `alice` and `bob`, whose passwords are their names. All these credentials are for local development only.

Stop the stack with `pixi run down`; its data is kept.

### Running the API outside Docker

```bash
cp .env.example .env
pixi run deps
pixi run python -m data_upload_template.main
```

The settings are explained in `.env.example` and in `src/data_upload_template/config.py`. Pending database migrations are applied when the API starts.

## How an upload works

1. The client sends the file's name, exact size and SHA-256 hash to `POST /projects/{project_id}/url/upload` and gets back a signed upload form.
2. It uploads the file to S3 with that form.
3. It calls `POST /projects/{project_id}/upload/complete` with the same details and the form's `key`. The API checks the stored file against them and registers it. A file that doesn't match is deleted.

`GET /files/{file_id}/url/download` returns a temporary download link.

Uploading needs the write or admin role in the project's organization; downloading needs only membership.

## Development

The tests start their own Postgres, so Docker must be running. S3 is mocked.

| Command | What it does |
|---|---|
| `pixi run -e dev test` | Run the tests |
| `pixi run -e dev coverage` | Run the tests and report coverage, line by line in `htmlcov/` |
| `pixi run -e dev lint` | Check for lint errors |
| `pixi run -e dev format-check` | Check the formatting |
| `pixi run migration 'add batches'` | Generate a migration from changes to the models |
| `pixi run -e dev erd` | Update the diagram below from the models |

`pixi task list` shows all tasks. Commits follow [Conventional Commits](https://www.conventionalcommits.org), from which release-please derives versions and the changelog.

## Architecture

```mermaid
flowchart LR
  client["Client<br>(browser)"]
  keycloak["Keycloak<br>(sign-in)"]
  api["API<br>(FastAPI)"]
  postgres[("Postgres")]
  s3[("S3 storage")]

  client -->|"signs in, gets a token"| keycloak
  client -->|"requests with the token"| api
  api -->|"fetches keys to verify tokens"| keycloak
  api -->|"stores users, organizations,<br>projects and file records"| postgres
  api -->|"checks, copies and deletes files"| s3
  client <-->|"uploads and downloads files directly,<br>with forms and links signed by the API"| s3
```

Files never pass through the API on their way to or from the client. The API only reads an upload from S3 to check it.

## Database

<!-- BEGIN_SQLALCHEMY_DOCS -->
```mermaid
erDiagram
  files {
    UUID id PK
    UUID project_id FK "indexed"
    VARCHAR(64) content_hash
    VARCHAR(255) content_type "nullable"
    DATETIME created_at
    VARCHAR(255) filename "nullable"
    VARCHAR(1024) key UK
    INTEGER size_bytes
    DATETIME updated_at
  }

  organization_members {
    UUID organization_id PK,FK
    UUID user_id PK,FK "indexed"
    DATETIME created_at
    ENUM role
    DATETIME updated_at
  }

  organizations {
    UUID id PK
    DATETIME created_at
    TEXT description "nullable"
    VARCHAR(255) name
    DATETIME updated_at
  }

  projects {
    UUID id PK
    UUID organization_id FK "indexed"
    DATETIME created_at
    TEXT description "nullable"
    VARCHAR(255) name
    DATETIME updated_at
  }

  users {
    UUID id PK
    DATETIME created_at
    VARCHAR(255) email UK "indexed"
    VARCHAR(255) keycloak_id UK
    VARCHAR(255) name "nullable"
    VARCHAR(255) preferred_username "nullable"
    DATETIME updated_at
  }

  projects ||--o{ files : project_id
  organizations ||--o| organization_members : organization_id
  users ||--o| organization_members : user_id
  organizations ||--o{ projects : organization_id

```
<!-- END_SQLALCHEMY_DOCS -->
