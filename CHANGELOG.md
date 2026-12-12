# Changelog

## 0.1.0 (early preview)

The first public release.

- Start and stop the dev services your repositories declare, and read their logs.
- See every git repository's branch, uncommitted files and how far it is ahead or behind.
- Checks for repository hygiene, document drift, package pins that disagree and contested ports.
- Open GitHub issues and pull requests per repository.
- A setup walkthrough on first run, and an installer that offers Python and git if they are missing.
- Windows only. The dashboard also runs on Linux, but starting and stopping services does not. macOS is untested.
- The version is shown beside the name at the top of the page, and `python server.py --version` prints it.
