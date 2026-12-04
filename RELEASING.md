# Releasing opami-protect

Notes for maintainers. The publish workflow is `.github/workflows/publish.yml`. It is switched off until launch.

## Before launch

- Nothing is published, and the repo stays private.
- Do not create the `PYPI_PUBLISH_ENABLED` repository variable.
- Do not push `v*` tags. `git ls-remote --tags origin 'v*'` must print nothing.
- Do not register on TestPyPI.
- Do not reserve the package name on PyPI.

## At launch (maintainers only, after the launch go)

1. Make the GitHub repo `opamiai/opami-protect-python` public.
2. Set the GitHub About text and topics: `gh repo edit opamiai/opami-protect-python --description "A Python client that replaces personal data (PII) in LLM prompts with placeholders and puts the real details back on your machine; the model runs in the EU." --homepage https://console.opami.ai/docs --add-topic pii,redaction,llm,privacy,gdpr,pseudonymization,python,data-protection`.
3. In the GitHub repo settings, create the environment `pypi`, restricted to tags `v*`, with a maintainer as required reviewer (leave "Prevent self-review" off). Then add a tag ruleset on `v*` that limits create, update and delete to the maintainers.
4. Log in to PyPI (with 2FA).
5. Just before steps 6 and 7, in the same sitting, add a pending trusted publisher: project `opami-protect`, owner `opamiai`, repository `opami-protect-python`, workflow `publish.yml`, environment `pypi`. Anyone can create a pending publisher for a name nobody has claimed, so keep the gap between this step and the first upload short.
6. Create the repository variable `PYPI_PUBLISH_ENABLED` with the value `true`.
7. Check `src/opami_protect/_version.py`. Before the tag is pushed, run this read-only check:
   - `gh api repos/opamiai/opami-protect-python/environments/pypi` lists a reviewer.
   - In `gh api repos/opamiai/opami-protect-python/rulesets`, pick the ruleset whose `target` is `tag`. Then `gh api repos/opamiai/opami-protect-python/rulesets/<id>` shows `refs/tags/v*` in `conditions.ref_name.include`.
   - If either is missing, stop and do not push the tag.

   Then tag `v<version>` on `main` and push the tag.
8. Check `https://pypi.org/project/opami-protect/`, and confirm in your PyPI account that the project `opami-protect` is owned by your account.
9. Change the site cards in the same release.

## If something went wrong before launch

Use this if the variable was created by mistake, or a `v*` tag was pushed.

1. Delete the `PYPI_PUBLISH_ENABLED` repository variable, in the repo settings or with `gh variable delete PYPI_PUBLISH_ENABLED --repo opamiai/opami-protect-python`.
2. Delete the tag locally (`git tag -d <tag>`) and on GitHub (`git push origin :refs/tags/<tag>`).
3. Check that `git ls-remote --tags origin 'v*'` prints nothing and that `https://pypi.org/pypi/opami-protect/json` still returns 404.

## Later releases

Change `src/opami_protect/_version.py` in a pull request, merge it, then tag `v<version>` on `main` and push the tag.

Then approve the waiting `publish` job in the Actions run. The upload starts only after that approval.
