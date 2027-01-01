/* 7.0 MTK lib expects SensorManager::getInstanceForPackage(String16 const&)
 * to return SensorManager& (plain pointer in r0). Android 8.1 returns
 * sp<SensorManager> (sret), so the old shim corrupted the String16 temp.
 * Provide a reference-returning stub backed by a dummy object. */
static char g_dummy_sensor_mgr[64];

__attribute__((visibility("default")))
void* _ZN7android13SensorManager21getInstanceForPackageERKNS_8String16E(void* pkg)
{
    (void)pkg;
    return (void*)g_dummy_sensor_mgr;
}
