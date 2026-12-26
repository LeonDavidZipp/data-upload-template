# Rules

## General
- Use pixi, never uv: `pixi run -e dev pytest`.
- Never add `dotenv`; this is production code.

## Uploads
- Clients upload directly to S3, never through the server.
- Every upload must state its exact size and SHA-256; no maximum-size-only forms.
- Verify size, hash and content before registering a file.

## Database
- Every table has a `<Table>Read` model with all its columns and no relationships, covered by `tests/db/test_models_in_sync.py`.

## Tests
- Keep tests simple and readable: one scenario each.
- Assign repeated values to variables instead of repeating literals.
- Use `fastapi.status` constants, never plain status codes.
- Put helpers shared by database tests in `tests/db/_helpers.py`.
