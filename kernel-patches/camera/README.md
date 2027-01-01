# H3000S camera kernel drivers (for android 8.1 lineage-15.1 kernel 3.18.119)

Installed by `scripts/patch_camera.py`; enabled by `CAMERA_FIX=1` (default) in `scripts/build.sh`.

Sources (all GPLv2, MTK 3.18 legacy imgsensor/lens/cam_cal API):
- `imgsensor/s5k3l6_mipi_raw/`: `nokia-mt6750/android_kernel_nokia_mt6755` @ `e1176d4cad30f7987d0243dc3dbe8dbb508dbd81`
  (kernel 3.18.119; `drivers/misc/mediatek/imgsensor/src/mt6755/camera_project/ES2/s5k3l6_mipi_raw/`)
- `imgsensor/sp2509_mipi_raw/`: `SnowCat6/DOOGEE-kernel-3.18` @ `d58aaff41f5839311e2f2acfafe35365e6e1a72e`
  (`drivers/misc/mediatek/imgsensor/src/mt6735m/sp2509_mipi_raw/`; exports `SP2509_MIPI_RAW_SensorInit`)
- `imgsensor/gc2375_mipi_raw/`: `carlitros900/karnak_3.18.48` @ `2dffd7157180fb3ceb226598341ee44c3e25d1a8`
  (`drivers/misc/mediatek/imgsensor/src/mt8163/gc2375_mipi_raw/`)
- `lens/fp5510af/`: `nokia-mt6750/android_kernel_nokia_mt6755` @ `e1176d4cad30...`
  (`drivers/misc/mediatek/lens/main/common/fp5510af/`; `SetI2Cclient` return type aligned to `void` for this tree)
- `cam_cal_inc/cam_cal.h`, `cam_cal_inc/cam_cal_define.h`: EEBBK Android N 3.18.35 H3000S stock source
  (restores `sensorID/deviceID` + `COMPAT_CAM_CALIOC_S_WRITE` expected by 7.0 camera HAL)

Required because the stock 7.0 H3000S kernel's camera framework headers (`kd_imgsensor.h`,
`kd_imgsensor_define.h`, `kd_sensorlist.c`, lens/cam_cal framework) are byte-identical to the 8.1 kernel tree,
while the sensor/AF drivers were stripped from the public source release. Kernel sensor names are set to the
7.0 camera HAL strings: `s5k3l6mipiraw`, `sp2509mipiraw`, `gc2375mipi_raw`.
