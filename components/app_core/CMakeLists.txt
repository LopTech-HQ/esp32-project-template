# All production code, one folder per module (interface, header and source together).
# Shared so that main and the on-target test app build the same sources.
idf_component_register(
    SRCS
        "app/app.cpp"
        # TEMPLATE-EXAMPLE-BEGIN boot_counter
        "boot_counter/boot_counter.cpp"
        # TEMPLATE-EXAMPLE-END boot_counter
        "logger/logger.cpp"
        # TODO: Add each new module's sources here as the project grows, e.g.:
        #   "my_module/my_module.cpp"
    INCLUDE_DIRS
        "."
    # TEMPLATE-EXAMPLE-BEGIN boot_counter
    PRIV_REQUIRES
        nvs_flash
    # TEMPLATE-EXAMPLE-END boot_counter
    )
