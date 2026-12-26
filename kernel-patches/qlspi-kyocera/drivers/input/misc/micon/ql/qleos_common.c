/*
 * Kyocera QLSPI sensor-hub glue.
 *
 * h3000s QLSPI-only port: the full Kyocera sensor_micon driver stack is not
 * built, so these sensor-hub hooks are intentionally no-ops.  The QuickLogic
 * QLSPI transport itself (QLSPI_Init/Read/Write/Register_Isr...) is untouched.
 */
#include <linux/sensor_micon_common.h>

int sensor_ql_micon_probe(struct spi_device *client)
{
	return 0;
}

int sensor_ql_micon_remove(struct spi_device *client)
{
	return 0;
}

int sensor_ql_micon_suspend(struct device *dev)
{
	return 0;
}

int sensor_ql_micon_resume(struct device *dev)
{
	return 0;
}

void sensor_ql_micon_shutdown(struct spi_device *client)
{
}

void sensor_ql_micon_interrupt(uint64_t result)
{
}

void sensor_ql_micon_flush(int32_t type)
{
}

int32_t sensor_ql_micon_save_param(void)
{
	return 0;
}

int32_t sensor_ql_micon_load_param(void)
{
	return 0;
}
