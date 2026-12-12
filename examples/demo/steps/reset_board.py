"""Setup hook: clear the demo app's saved board so the scene starts fresh.

Runs before recording (the screen is still black), so a plain page.goto is fine.
localStorage is per origin, so we have to be on the site to clear it.
"""


def setup(ctx):
    ctx.page.goto(ctx.url("/tasks.html"), wait_until="load")
    ctx.page.evaluate("() => localStorage.clear()")
