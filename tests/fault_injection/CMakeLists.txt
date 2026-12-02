# Test-only faults (docs/skills/testing-strategy.md, "Fault injection"). The firmware always lists this
# component, and it compiles to nothing unless CONFIG_TEST_HOOK_FAULT_INJECTION and a fault's own option are
# on.
# sdkconfig.release pins them all off, and scripts/build_release.sh fails on any fault symbol in the ELF.
set(srcs)
if(CONFIG_TEST_HOOK_FAULT_INJECTION)
    if(CONFIG_TEST_HOOK_FAULT_BOOT_COUNTER)
        list(APPEND srcs "failing_boot_counter.cpp")
    endif()
    if(CONFIG_TEST_HOOK_FAULT_NVS_SET)
        list(APPEND srcs "nvs_set_wrap.cpp")
    endif()
endif()

# Requirements may not depend on the configuration (ESP-IDF reads them before it has one), so they are fixed.
if(srcs)
    # WHOLE_ARCHIVE: main.cpp's weak factories already satisfy every reference, so without it the linker would
    # never pull in the strong ones from this component.
    idf_component_register(SRCS ${srcs} PRIV_REQUIRES app_core nvs_flash WHOLE_ARCHIVE)
else()
    idf_component_register(PRIV_REQUIRES app_core nvs_flash)
endif()

# Linker wrap: every call to nvs_set_u32() in the firmware goes to __wrap_nvs_set_u32() (nvs_set_wrap.cpp).
if(CONFIG_TEST_HOOK_FAULT_INJECTION AND CONFIG_TEST_HOOK_FAULT_NVS_SET)
    target_link_libraries(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=nvs_set_u32")
endif()
