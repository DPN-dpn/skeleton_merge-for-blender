def register():
    from . import injector, properties, updater, utils

    utils.register()
    properties.register()
    injector.register()
    updater.register()


def unregister():
    from . import injector, properties, updater, utils

    updater.unregister()
    injector.unregister()
    properties.unregister()
    utils.unregister()
