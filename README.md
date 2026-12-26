# data-upload-template

A FastAPI backend for uploading data files. Users sign in through Keycloak and work in organizations, whose projects hold the files. Clients upload directly to S3; the API checks each file's size, SHA-256 hash and content before registering it.

<!-- BEGIN_TEMPLATE -->
## Starting a project from this template

Create a repository from it, then give the project its own name:

```bash
pixi run rename invoices
```

This changes the name everywhere, including the Python package, the Keycloak realm and the S3 bucket. Leave "api" out of the name, since the Keycloak clients add their own `-api` and `-frontend`. Do it before starting the stack for the first time. The script then removes itself and this section.

<!-- END_TEMPLATE -->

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
| Mailpit (catches all mail) | http://localhost:8025 | |
| RustFS console (S3 storage) | http://localhost:9001 | `rustfsadmin` / `rustfsadmin` |

The Keycloak realm comes with two test users, `alice` and `bob`, whose passwords are their names. All these credentials are for local development only.

To call the API from its documentation page, choose "Authorize" there and sign in. New users can register on the same sign-in page; the mail to verify their address arrives in Mailpit, and they choose a password after following its link. The API rejects users whose address is not verified.

The realm in `keycloak/config.json` is only imported on the first start. Later changes to it have to be made in Keycloak's admin console too.

Stop the stack with `pixi run down`; its data is kept.

### Running the API outside Docker

```bash
cp .env.example .env
pixi run deps
pixi run python -m data_upload_template.main
```

The settings are explained in `.env.example` and in `src/data_upload_template/config.py`. Pending database migrations are applied when the API starts.

### Running it on a server

`compose.prod.yaml` puts [Caddy](https://caddyserver.com) in front of the stack. It gets the TLS certificates, and is the only service reachable from outside:

| Address | Service |
|---|---|
| `https://api.DOMAIN` | API |
| `https://auth.DOMAIN` | Keycloak |
| `https://s3.DOMAIN` | S3 storage |

1. Point the three names to the server, and open ports 80 and 443.
2. Copy `.env.prod.example` to `.env.prod` and fill it in. You need a mail server.
3. Run `pixi run prod`.

The test users are disabled there, and mail goes to the real mail server instead of Mailpit. Set up backups of the Docker volumes yourself.

## How an upload works

1. The client sends the file's name, exact size and SHA-256 hash to `POST /projects/{project_id}/url/upload` and gets back a signed upload form.
2. It uploads the file to S3 with that form.
3. It calls `POST /projects/{project_id}/upload/complete` with the same details and the form's `key`. The API checks the stored file against them and registers it. A file that doesn't match is deleted.

An upload that is never completed is deleted from S3 after a day. Compose sets this up as an expiry rule on `uploads/`; with a bucket of your own, add the same rule there.

| Endpoint | What it does |
|---|---|
| `GET /projects/{project_id}/files` | Lists a project's files |
| `GET /files/{file_id}` | Returns one file's details |
| `GET /files/{file_id}/url/download` | Returns a temporary download link |
| `DELETE /files/{file_id}` | Deletes a file, also from S3 |
| `POST /projects/{project_id}/files/delete` | Deletes up to 1000 files of a project at once |

Uploading and deleting need the write or admin role in the project's organization; everything else needs only membership.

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

### Dependencies left out to keep the image small

The Docker image only contains what the code uses today. Some optional parts of the libraries are therefore missing. Add them with `pixi add <package>` once a feature needs them:

| Package | Needed for |
|---|---|
| `pyarrow` | Polars features built on Arrow, such as `to_arrow()`, `to_pandas()` and `use_pyarrow=True`; it also makes reading Excel files faster |
| `numpy` | Polars' `to_numpy()` and NumPy functions on columns. It is installed today only because dataframely needs it, so add it yourself before importing it |
| `pandas` | `to_pandas()`, together with `pyarrow` |
| `python-multipart` | FastAPI endpoints that take form fields or uploaded files |
| `email-validator` | Pydantic's `EmailStr` |

FastAPI is installed as `fastapi-core`, without its command-line tool and optional extras. The `uvloop` and `httptools` packages are listed on their own, because uvicorn uses them to serve requests faster.

## Architecture

```mermaid
flowchart LR
  client["Client<br>(browser)"]
  keycloak["Keycloak<br>(sign-in)"]
  api["API<br>(FastAPI)"]
  postgres[("Postgres")]
  s3[("S3 storage")]
  mail["Mail server<br>(Mailpit locally)"]

  client -->|"signs in, gets a token"| keycloak
  client -->|"requests with the token"| api
  keycloak -->|"sends links to verify addresses"| mail
  api -->|"fetches keys to verify tokens"| keycloak
  api -->|"stores users, organizations,<br>projects and file records"| postgres
  api -->|"checks, copies and deletes files"| s3
  client <-->|"uploads and downloads files directly,<br>with forms and links signed by the API"| s3
```

In production, the client reaches Keycloak, the API and S3 through Caddy, which handles TLS.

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
