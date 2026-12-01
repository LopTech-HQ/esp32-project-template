# Composition root only. Production code lives in components/app_core.
idf_component_register(
    SRCS
        "main.cpp"
    REQUIRES
        app_core)
