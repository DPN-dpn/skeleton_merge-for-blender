def register():
    from . import operators, panel

    operators.register()
    panel.register()


def unregister():
    from . import operators, panel

    panel.unregister()
    operators.unregister()
