"""Blueprint registration."""


def register_blueprints(app):
    from . import active, ai, auth, billing, logs, notifications, profiles, settings, users

    for module in (auth, users, profiles, active, billing, logs, ai, settings, notifications):
        app.register_blueprint(module.bp)
