"""Run hook: read the board, caption the progress, and point at the Done column."""


def step(page, ctx):
    done = page.locator(".col-done .card").count()
    total = done + page.locator(".col-todo .card").count()
    ctx.caption(f"{done} of {total} tasks done. The board remembers where you left it.")
    ctx.highlight(".col-done")
    ctx.move(".col-done h2")
    ctx.hold(4)
