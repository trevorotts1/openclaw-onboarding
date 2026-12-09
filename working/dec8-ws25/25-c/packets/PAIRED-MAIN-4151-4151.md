# Review packet: PAIRED-MAIN-4151  repo=onb  pr=4151  head=826646db3668f98f1748151b0d8124959beb1f4e

## The change
```
tests/unit/interview-paired-acceptance.test.py | 16 +++++++++++-----
 1 file changed, 11 insertions(+), 5 deletions(-)
```

## Files
- tests/unit/interview-paired-acceptance.test.py

## Mechanical checks
- forbidden file touched: no
- model/provider/credential/budget write: no
- version files in the diff: none
- head is the head that landed: n/a (open)

## The tests this unit names
- tests/unit/interview-paired-acceptance.test.py

## Diff (unified)
```diff
diff --git a/tests/unit/interview-paired-acceptance.test.py b/tests/unit/interview-paired-acceptance.test.py
index 811f36f70..e6ee1c64e 100755
--- a/tests/unit/interview-paired-acceptance.test.py
+++ b/tests/unit/interview-paired-acceptance.test.py
@@ -530,15 +530,21 @@ class RealPairedMint(unittest.TestCase):
                     break
         record('service_headers_carried_end_to_end', headers_ok,
                'the edge never saw Bearer + CF-Access-Client-Id/-Secret on a real readiness/invitation request')
-        # An incomplete service pair is refused BEFORE any network call.
+        # LINK-7: the Cloudflare service pair is OPTIONAL — the box does not
+        # need a Cloudflare service password to check itself. A lone half is
+        # meaningless, so it is ignored, never a refusal; a complete pair is
+        # still carried (the assertion above proves that half).
         incomplete = dict(f.validator_env)
         incomplete.pop('CF_ACCESS_CLIENT_SECRET', None)
         try:
-            self.validator.curl_auth_config(incomplete)
-        except self.validator.Pending:
-            record('incomplete_service_pair_refused', True, '')
+            lone = self.validator.curl_auth_config(incomplete)
+        except self.validator.Pending as exc:
+            record('incomplete_service_pair_ignored', False, f'a lone CF Access half was refused: {exc}')
         else:
-            record('incomplete_service_pair_refused', False, 'an incomplete CF Access pair was accepted')
+            record('incomplete_service_pair_ignored',
+                   'CF-Access-Client-Id' not in lone and 'CF-Access-Client-Secret' not in lone
+                   and 'Authorization: Bearer ' in lone,
+                   'a lone CF Access half was carried onto the request (it must be dropped)')
 
     def test_03_wrong_identity_fails_the_real_validator(self):
         f = self.fixture

```

## Reviewer's verdict
PASS / FAIL, tests named, blocking only for (a) client work lost or overwritten, (b) a box left broken, (c) a false green.

## What this executor did not do
It did not run the unit's tests (they need the unit's own fixtures and, for some, the repository's full deps); the reviewer runs them. It did not judge code quality.
