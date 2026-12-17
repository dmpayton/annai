"""Auth hook: sign the demo user in.

The demo app has no real login. account.html shows a "Sign in" wall unless the
demo_session cookie is set, so this hook just returns that cookie. annai calls
cookies(ctx) at the start of every recorded scene, before anything is filmed.
"""


def cookies(ctx):
    return [{"name": "demo_session", "value": "sam-rivera", "url": ctx.base_url}]
