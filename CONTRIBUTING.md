# Contributing

## Pull requests

Pull request titles follow [Conventional Commits](https://www.conventionalcommits.org), such as `feat: list a project's files`, which CI checks. Pull requests are merged by squashing, so that each title becomes one commit on `main`.

## Releases

From the commits on `main`, release-please keeps a release pull request up to date, with the next version and the changelog. Merging it publishes the release.

## Repository setup

Release-please and the weekly update of `pixi.lock` open pull requests with a token from the repository secret `BOT_TOKEN`. With the workflow's own token, CI would not run on those pull requests.

1. Create a [fine-grained personal access token](https://github.com/settings/personal-access-tokens/new) for this repository only, with read and write access to contents, issues and pull requests.
2. Add it under Settings → Secrets and variables → Actions as `BOT_TOKEN`.
3. Note when it expires.
