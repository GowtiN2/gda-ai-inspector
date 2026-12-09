# Private source and Windows executable distribution

## Private source repository

The local source root for the `GowtiN2/gda-ai-inspector` repository is this
`PyWinAuto` folder. Include the reusable framework, Inspector, documentation,
and existing test-case scripts. `.gitignore` excludes local `.env` files,
customer CSV data, generated reports/screenshots, Python environments, caches,
and build output.

Before sharing access, review the staged files and confirm that all test
scripts use environment variables for credentials. Keep `.env` files and
customer data out of Git, even in a private repository. Grant access only to
intended collaborators and enable multifactor authentication on the GitHub
account.

A private repository controls who can access the source; it does not prevent
authorized collaborators from modifying or copying a clone. Agree on a
proprietary license with a qualified lawyer before distributing the
executable outside your organization. Do not treat packaging as a substitute
for licensing.

## Build the Inspector executable

Build on Windows using the project's Python environment:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\build_exe.ps1
```

The single-file windowed executable is created at:

```text
dist\GDA AI Inspector.exe
```

The packaged Inspector includes the Python runtime and its UI automation
dependencies. Draft runs launched from the packaged app run through that
runtime. The Inspector creates a `Test Cases` folder beside the executable for
draft data and saved scripts. If you also distribute example test cases,
provide them separately and remove local `.env` files, customer data, and
generated `Reports` first.

The executable is not tamper-proof and does not conceal code from a determined
analyst. For published releases, use a code-signing certificate so recipients
can verify the publisher and detect changes after signing. The certificate
private key must remain under your control; do not commit it to the repository.

## Publishing a release

After creating the private GitHub repository, push only after reviewing the
files and setting the intended repository-local Git author identity. For an
executable release, share the built `.exe` through an access-controlled
release or company file-sharing location. Include its version, release notes,
license, and third-party notices. Do not upload `.env` files, customer data,
signing keys, or reports.
