"""Interpret the HarmonyOS SDK verify-profile result, never a caller-provided raw profile."""


def accepts_release(result, bundle):
    # verify-profile -outFile yields a VerificationResult, with the verified profile under content.
    if not isinstance(result, dict) or result.get('verifiedPassed') is not True:
        return False
    content = result.get('content')
    if not isinstance(content, dict) or content.get('type') != 'release':
        return False
    details = content.get('bundle-info')
    return (isinstance(details, dict) and isinstance(bundle, str) and bool(bundle)
            and details.get('bundle-name') == bundle)
