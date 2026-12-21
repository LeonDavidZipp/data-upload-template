# To do

In the suggested order.

## 1. Fix `auth.py`

Two tests in `tests/app/dependencies/test_auth_token.py` fail until the first two are done.

- [ ] Reject tokens without an expiry (`exp`).
- [ ] Return 401 instead of 500 for an invalid email address.
- [ ] Decide on unverified emails: anyone can register with a colleague's address and be given their access. The fix is to require `email_verified` in the API and turn on email verification in `keycloak/config.json`.

## 2. Finish the routers

- [ ] Register the projects, organizations and members routers in `src/data_upload_template/app/routers/__init__.py`. None of their endpoints are reachable until then.

## 3. Add the missing tests

CI requires 80% coverage; it was 79% when last measured.

- [ ] Projects, organizations and members routers: each endpoint's normal result, plus one "denied" test each.
- [ ] The last admin can neither leave nor be demoted or removed.
- [ ] Adding a member twice, or by an unknown email address.
- [ ] Deleting a project or organization also removes its files from S3.
- [ ] `delete_many` in the S3 client, which those deletions rely on.
- [ ] `/me`, the health checks, app startup and the logging setup.

## 4. Commit

- [ ] The `members.py` and `organizations.py` routers.
- [ ] The auth tests, together with the `auth.py` fixes.
- [ ] `AGENTS.md`, `README.md` and this file.

## 5. Set up GitHub and merge

- [ ] Allow GitHub Actions to create pull requests (Settings → Actions → General), which release-please needs.
- [ ] Run `.github/workflows/test-lint.yaml` on pushes to `main` too. Otherwise release pull requests are never checked.
- [ ] Push, open the pull request, and merge it once CI passes.

## Done

- [x] Add a README with the database diagram.
