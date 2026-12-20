# Test-only faults (docs/standards/testing-strategy.md, "Fault injection"). The firmware always lists this
# component, and it compiles to nothing unless CONFIG_TEST_HOOK_FAULT_INJECTION and a fault's own option are
# on.
# sdkconfig.release pins them all off, and scripts/release/build_release.sh fails on any fault symbol in the
# ELF.
set(srcs)
if(CONFIG_TEST_HOOK_FAULT_INJECTION)
    # One source per fault, built only when the fault's own option is on (Kconfig in this folder), e.g.:
    #   if(CONFIG_TEST_HOOK_FAULT_SENSOR_READ)
    #       list(APPEND srcs "failing_sensor.cpp")
    #   endif()
    # TEMPLATE-EXAMPLE-BEGIN faults
    if(CONFIG_TEST_HOOK_FAULT_BOOT_COUNTER)
        list(APPEND srcs "failing_boot_counter.cpp")
    endif()
    if(CONFIG_TEST_HOOK_FAULT_NVS_SET)
        list(APPEND srcs "nvs_set_wrap.cpp")
    endif()
    # TEMPLATE-EXAMPLE-END faults
endif()

# Requirements may not depend on the configuration (ESP-IDF reads them before it has one), so they are fixed:
# every component any fault needs.
set(requires app_core)
# TEMPLATE-EXAMPLE-BEGIN faults
list(APPEND requires nvs_flash)
# TEMPLATE-EXAMPLE-END faults
if(srcs)
    # WHOLE_ARCHIVE: main.cpp's weak factories already satisfy every reference, so without it the linker would
    # never pull in the strong ones from this component.
    idf_component_register(SRCS ${srcs} PRIV_REQUIRES ${requires} WHOLE_ARCHIVE)
else()
    idf_component_register(PRIV_REQUIRES ${requires})
endif()

# A linker-wrap fault adds its -Wl,--wrap=<function> here, under the same options as its source.
# TEMPLATE-EXAMPLE-BEGIN faults
# Linker wrap: every call to nvs_set_u32() in the firmware goes to __wrap_nvs_set_u32() (nvs_set_wrap.cpp).
if(CONFIG_TEST_HOOK_FAULT_INJECTION AND CONFIG_TEST_HOOK_FAULT_NVS_SET)
    target_link_libraries(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=nvs_set_u32")
endif()
# TEMPLATE-EXAMPLE-END faults
