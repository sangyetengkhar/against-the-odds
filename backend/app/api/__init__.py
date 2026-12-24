"""The HTTP layer: the FastAPI application's middleware, responses, errors and routes.

Domain logic stays in the feature packages (app.football, app.matches, ...); this package only
turns requests into calls on them and their results into Express-compatible responses.
"""
