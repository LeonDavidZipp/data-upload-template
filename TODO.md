# To do

In the suggested order.

## 1. Update existing Keycloak instances

The realm file is only imported on the first start, so in older instances these have to be set in the admin console. The API now rejects users with unverified addresses.

- [ ] Set the mail server and turn on "Verify email".
- [ ] Allow the API's `/docs/oauth2-redirect` address and origin in the `data-uploads-frontend` client.

## 2. Add the missing tests

- [ ] `delete_many` in the S3 client: failures and more than 1000 files. Deleting projects and organizations relies on it.
- [ ] App startup and the logging setup.

## 3. Commit

- [ ] The three newly registered routers and their tests.
- [ ] The `auth.py` fixes and their tests.
- [ ] `AGENTS.md`, `README.md` and this file.

## 4. Set up GitHub and merge

- [ ] Allow GitHub Actions to create pull requests (Settings → Actions → General), which release-please needs.
- [ ] Run `.github/workflows/test-lint.yaml` on pushes to `main` too. Otherwise release pull requests are never checked.
- [ ] Push, open the pull request, and merge it once CI passes.

## Done

- [x] Add a README with the database diagram.
- [x] Reject tokens without an expiry, and those with an invalid email address.
- [x] Register the projects, organizations and members routers.
- [x] Test all routers, and that every endpoint except the health checks needs a token.
- [x] Enforce email verification, with Mailpit as the local mail server.
- [x] Add Caddy and a production stack.
- [x] Add endpoints to list, view and delete files.
- [x] Delete uploads that are never completed.
- [x] Add a readiness check that tests the database.
