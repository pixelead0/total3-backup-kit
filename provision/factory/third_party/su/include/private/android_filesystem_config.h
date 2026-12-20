/*
 * Minimal stand-in for AOSP system/core/libcutils/include/private/android_filesystem_config.h,
 * which is not part of the NDK. su.cpp only needs these two ids; the values are the AOSP ones
 * (system/core/libcutils/include/private/android_filesystem_config.h, android15-qpr2-release).
 */
#pragma once
#define AID_ROOT 0     /* traditional unix root user */
#define AID_SHELL 2000 /* adb and debug shell user */
