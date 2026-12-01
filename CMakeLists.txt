# The following lines of boilerplate have to be in your project's CMakeLists
# in this exact order for cmake to work correctly
cmake_minimum_required(VERSION 3.5)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# Firmware version. version.txt is the one version source (docs/release_process.md, "Versions and changelog").
# A plain build reports <version>-dev+<git sha>, so a dev image never looks like a release. Only
# scripts/build_release.sh --type release sets PROJECT_VER (with PROJECT_RELEASE_BUILD), in its own build
# directory, after the release check. Any other PROJECT_VER, such as one an older release script cached in
# build/, stays in the CMake cache and would label every later build, so it is dropped here.
if(DEFINED CACHE{PROJECT_VER} AND NOT PROJECT_RELEASE_BUILD)
    message(WARNING "Ignoring PROJECT_VER=${PROJECT_VER} from the CMake cache: only "
                    "scripts/build_release.sh --type release sets the version.")
    unset(PROJECT_VER CACHE)
endif()
if(NOT DEFINED PROJECT_VER)
    file(STRINGS "${CMAKE_CURRENT_LIST_DIR}/version.txt" _version LIMIT_COUNT 1)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${CMAKE_CURRENT_LIST_DIR}/version.txt")
    # ESP-IDF's git_describe also re-runs CMake when HEAD moves. --exclude=* skips tags: always the commit
    # SHA, plus -dirty with local changes.
    git_describe(_git_revision "${CMAKE_CURRENT_LIST_DIR}" "--exclude=*")
    if(_git_revision MATCHES "NOTFOUND")
        set(PROJECT_VER "${_version}-dev")
    else()
        set(PROJECT_VER "${_version}-dev+${_git_revision}")
    endif()
endif()

project(Project)
