# Sourced by the iOS build scripts: the C++ libraries built by cmake from a
# crate's build script (Manifold, through forme-poly) run cmake with no
# target of their own, so it built for the Mac ("using sysroot for 'MacOSX'
# but targeting 'iPhone'"). CMake (3.21+) takes CMAKE_TOOLCHAIN_FILE from
# the environment: a toolchain for the SDK given ($1: iphoneos or
# iphonesimulator). The architecture cached and forced: on an Intel Mac
# the libraries it fetches (Clipper2) took the host's x86_64.
SDK_NAME="$1"
TC="$PWD/target/cmake-$SDK_NAME.cmake"
mkdir -p "$PWD/target"
cat > "$TC" <<TOOLCHAIN
set(CMAKE_SYSTEM_NAME iOS)
set(CMAKE_OSX_ARCHITECTURES arm64 CACHE STRING "" FORCE)
set(CMAKE_OSX_DEPLOYMENT_TARGET 16.0)
set(CMAKE_OSX_SYSROOT "$(xcrun --sdk "$SDK_NAME" --show-sdk-path)")
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)
TOOLCHAIN
export CMAKE_TOOLCHAIN_FILE="$TC"
