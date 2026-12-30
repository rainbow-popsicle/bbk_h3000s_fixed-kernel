/*
 * h3000s ql_voice port (reconstructed from the stock 3.18.35 kernel).
 *
 * Provides the /dev/qls3voice_cmd memory proxy and the qls3voice_event input
 * device expected by libqlvoicecontrol.so.  The command format and the shared
 * S3 event ring are from the vendor binary:
 *   ffffffc00068f650 s3voice_dev_write
 *   ffffffc00068f944 s3voice_dev_read
 *   ffffffc00068fc58 process_voice_event
 *   ffffffc0006900c4 register_s3voice_dev
 *   ffffffc000e62a74 s3voice_dev_init
 */
#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/fs.h>
#include <linux/device.h>
#include <linux/input.h>
#include <linux/slab.h>
#include <linux/uaccess.h>
#include <linux/errno.h>
#include <linux/delay.h>
#include <linux/workqueue.h>
#include <linux/mutex.h>
#include <linux/jiffies.h>
#include <linux/string.h>
#include <linux/ql/qlspi.h>

#define QL_VOICE_WRITE_MAGIC	0x0a0a0a0a
#define QL_VOICE_READ_MAGIC	0xfafafafa

#define QL_VOICE_RING_ADDR	0x2007c000
#define QL_VOICE_EVENTS_ADDR	0x2007c008
#define QL_VOICE_RING_SLOTS	10
#define QL_VOICE_KEY_CODE	730

struct qlvoice_cmd {
	u32 magic;
	u32 op;
	u32 addr;
	u32 len;
	u32 flag;
	u32 value;
};

static unsigned int qlvoice_major;
static struct class *qlvoice_class;
static struct device *qlvoice_dev;
static struct input_dev *qlvoice_input;
static int qlvoice_opened;
static unsigned int qlvoice_isr_count;
static unsigned int qlvoice_write_enter_count;
static unsigned long qlvoice_poll_until;
static struct delayed_work qlvoice_poll_work;
static DEFINE_MUTEX(qlvoice_event_lock);

static QL_Status qlvoice_process_event_locked(void *data);
static QL_Status qlvoice_process_event(void *data);
static void qlvoice_poll_work_func(struct work_struct *work);

static int qlvoice_open(struct inode *inode, struct file *file)
{
	if (qlvoice_opened)
		return -EBUSY;

	qlvoice_opened++;
	nonseekable_open(inode, file);
	return 0;
}

static int qlvoice_release(struct inode *inode, struct file *file)
{
	if (!qlvoice_opened)
		return -ENXIO;

	qlvoice_opened--;
	return 0;
}

static ssize_t qlvoice_write(struct file *file, const char __user *buf,
			     size_t count, loff_t *ppos)
{
	struct qlvoice_cmd cmd;
	void *tmp;
	int ret;

	qlvoice_write_enter_count++;
	if (qlvoice_write_enter_count <= 80)
		pr_info("ql_voice write entry #%u: count=%zu\n",
			qlvoice_write_enter_count, count);
	if (count < sizeof(cmd)) {
		pr_err("ql_voice write: short command %zu\n", count);
		return -EFAULT;
	}
	if (copy_from_user(&cmd, buf, sizeof(cmd))) {
		pr_err("ql_voice write: copy_from_user header failed\n");
		return -EFAULT;
	}
	pr_info("ql_voice write: count=%zu magic=%08x op=%u addr=%08x len=%u flag=%u value=%08x\n",
		count, cmd.magic, cmd.op, cmd.addr, cmd.len, cmd.flag, cmd.value);

	if (cmd.magic != QL_VOICE_WRITE_MAGIC)
		return -EFAULT;
	if (cmd.len == 0)
		return 0;
	if (cmd.op != 2)
		return -EFAULT;

	if (count == sizeof(cmd)) {
		/* 24-byte command: value is carried in the header. */
		ret = QLSPI_Write_S3_Mem(cmd.addr, (uint8_t *)&cmd.value, 4);
		pr_info("ql_voice write4: ret=%d\n", ret);
		if (ret != QL_STATUS_OK)
			return -EFAULT;
		{
			u32 rb = 0, idx_a[2] = { 0, 0 };
			int rr = QLSPI_Read_S3_Mem(cmd.addr, (uint8_t *)&rb, 4);
			int ri = QLSPI_Read_S3_Mem(QL_VOICE_RING_ADDR,
						  (uint8_t *)idx_a, 8);
			pr_info("ql_voice write4 verify: cur=%08x readret=%d ring=%u/%u ringret=%d\n",
				rb, rr, idx_a[0], idx_a[1], ri);
		}
		if (cmd.flag) {
			ret = QLSPI_Trigger_Intr();
			pr_info("ql_voice write4 trigger: ret=%d\n", ret);
			if (ret == QL_STATUS_OK) {
				u32 ia[2] = { 0, 0 };
				int tries;

				for (tries = 0; tries < 50; tries++) {
					msleep(20);
					if (QLSPI_Read_S3_Mem(QL_VOICE_RING_ADDR,
							     (uint8_t *)ia, 8) == QL_STATUS_OK &&
					    ia[1] != ia[0])
						break;
				}
				pr_info("ql_voice postwrite poll: tries=%d ring=%u/%u\n",
					tries, ia[0], ia[1]);
				if (ia[1] != ia[0])
					qlvoice_process_event(NULL);
			}
			if (ret != QL_STATUS_OK)
				return -EFAULT;
		}
		return 0;
	}

	tmp = kmalloc(cmd.len, GFP_KERNEL);
	if (!tmp)
		return -EFAULT;
	if (copy_from_user(tmp, buf + sizeof(cmd), cmd.len)) {
		kfree(tmp);
		return -EFAULT;
	}
	ret = QLSPI_Write_S3_Mem(cmd.addr, tmp, cmd.len);
	pr_info("ql_voice writebuf: ret=%d\n", ret);
	kfree(tmp);
	if (ret != QL_STATUS_OK)
		return -EFAULT;
	if (cmd.flag) {
		ret = QLSPI_Trigger_Intr();
		pr_info("ql_voice writebuf trigger: ret=%d\n", ret);
		if (ret != QL_STATUS_OK)
			return -EFAULT;
		{
			u32 ia[2] = { 0, 0 };
			int tries;

			for (tries = 0; tries < 50; tries++) {
				msleep(20);
				if (QLSPI_Read_S3_Mem(QL_VOICE_RING_ADDR,
						     (uint8_t *)ia, 8) == QL_STATUS_OK &&
				    ia[1] != ia[0])
					break;
			}
			if (ia[1] != ia[0])
				qlvoice_process_event(NULL);
		}
	}
	return 0;
}

static ssize_t qlvoice_read(struct file *file, char __user *buf,
			    size_t count, loff_t *ppos)
{
	struct qlvoice_cmd cmd;
	void *tmp;
	int ret;

	if (count < sizeof(cmd)) {
		pr_err("ql_voice read: short buffer %zu\n", count);
		return -EFAULT;
	}
	if (copy_from_user(&cmd, buf, sizeof(cmd)))
		return -EFAULT;

	if (cmd.magic != QL_VOICE_READ_MAGIC)
		return -EFAULT;
	if (cmd.len == 0)
		return -EFAULT;
	if (cmd.op != 2)
		return -EFAULT;

	tmp = kmalloc(cmd.len, GFP_KERNEL);
	if (!tmp)
		return -EFAULT;
	ret = QLSPI_Read_S3_Mem(cmd.addr, tmp, cmd.len);
	pr_info("ql_voice read: count=%zu addr=%08x len=%u ret=%d\n",
		count, cmd.addr, cmd.len, ret);
	if (ret != QL_STATUS_OK) {
		kfree(tmp);
		return -EFAULT;
	}
	/* Stock copies back to the start of the same user buffer. */
	if (copy_to_user(buf, tmp, cmd.len)) {
		kfree(tmp);
		return -EFAULT;
	}
	kfree(tmp);
	return 0;
}

static QL_Status qlvoice_process_event_locked(void *data)
{
	u32 idx[2];
	u32 ev[2];
	u32 head, tail, count, i, slot;
	int ret;

	if (!qlvoice_input)
		return QL_STATUS_ERROR;

	ret = QLSPI_Read_S3_Mem(QL_VOICE_RING_ADDR, (uint8_t *)idx, 8);
	if (ret != QL_STATUS_OK)
		return QL_STATUS_OK;

	head = idx[0];
	tail = idx[1];
	qlvoice_isr_count++;
	if (qlvoice_isr_count <= 40)
		pr_info("ql_voice isr #%u: head=%u tail=%u\n",
			qlvoice_isr_count, head, tail);
	count = (tail >= head) ? (tail - head) :
				 (tail + QL_VOICE_RING_SLOTS - head);
	if (count < 1 || count > QL_VOICE_RING_SLOTS - 1)
		return QL_STATUS_OK;

	for (i = 0; i < count; i++) {
		slot = head + i;
		if (slot >= QL_VOICE_RING_SLOTS)
			slot -= QL_VOICE_RING_SLOTS;
		ret = QLSPI_Read_S3_Mem(QL_VOICE_EVENTS_ADDR + slot * 8,
					(uint8_t *)ev, 8);
		if (ret != QL_STATUS_OK)
			break;
		if (qlvoice_isr_count <= 40)
			pr_info("ql_voice isr evt slot=%u: %08x %08x\n",
				slot, ev[0], ev[1]);
		input_event(qlvoice_input, EV_REL, 9, 0);
		input_event(qlvoice_input, EV_REL, 10, 0);
		input_event(qlvoice_input, EV_REL, 0, (int)ev[0]);
		input_event(qlvoice_input, EV_REL, 1, (int)ev[1]);
		input_event(qlvoice_input, EV_SYN, SYN_REPORT, 0);
	}

	/* Stock advances the read index to the captured write index. */
	ret = QLSPI_Write_S3_Mem(QL_VOICE_RING_ADDR, (uint8_t *)&tail, 4);
	if (qlvoice_isr_count <= 40) {
		u32 check = 0xdeadbeef;
		int ret2 = QLSPI_Read_S3_Mem(QL_VOICE_RING_ADDR,
					    (uint8_t *)&check, 4);
		pr_info("ql_voice isr ack: tail=%u write_ret=%d readback_ret=%d check=%08x\n",
			tail, ret, ret2, check);
	}
	return QL_STATUS_OK;
}

static QL_Status qlvoice_process_event(void *data)
{
	QL_Status ret;

	mutex_lock(&qlvoice_event_lock);
	ret = qlvoice_process_event_locked(data);
	mutex_unlock(&qlvoice_event_lock);
	return ret;
}

static void qlvoice_poll_work_func(struct work_struct *work)
{
	u32 idx[2];

	if (time_after(jiffies, qlvoice_poll_until))
		return;
	if (QLSPI_Read_S3_Mem(QL_VOICE_RING_ADDR, (uint8_t *)idx, 8) ==
	    QL_STATUS_OK && idx[1] != idx[0]) {
		pr_info("ql_voice pollwork: head=%u tail=%u\n", idx[0], idx[1]);
		qlvoice_process_event(NULL);
	}
	if (time_before(jiffies, qlvoice_poll_until))
		schedule_delayed_work(&qlvoice_poll_work,
				      msecs_to_jiffies(20));
}

static const struct file_operations qlvoice_fops = {
	.owner = THIS_MODULE,
	.open = qlvoice_open,
	.release = qlvoice_release,
	.read = qlvoice_read,
	.write = qlvoice_write,
	.llseek = no_llseek,
};

static int __init qlvoice_init(void)
{
	int ret;

	ret = register_chrdev(0, "qls3voice_cmd", &qlvoice_fops);
	if (ret < 0) {
		pr_err("ql_voice: register_chrdev failed %d\n", ret);
		return ret;
	}
	qlvoice_major = ret;

	qlvoice_class = class_create(THIS_MODULE, "QL_voice");
	if (IS_ERR(qlvoice_class)) {
		pr_err("ql_voice: class_create failed\n");
		unregister_chrdev(qlvoice_major, "qls3voice_cmd");
		return PTR_ERR(qlvoice_class);
	}

	qlvoice_dev = device_create(qlvoice_class, NULL,
				    MKDEV(qlvoice_major, 0), NULL,
				    "qls3voice_cmd");
	if (IS_ERR(qlvoice_dev)) {
		pr_err("ql_voice: device_create failed\n");
		class_destroy(qlvoice_class);
		unregister_chrdev(qlvoice_major, "qls3voice_cmd");
		return PTR_ERR(qlvoice_dev);
	}

	qlvoice_input = input_allocate_device();
	if (!qlvoice_input) {
		pr_err("ql_voice: input_allocate_device failed\n");
		device_destroy(qlvoice_class, MKDEV(qlvoice_major, 0));
		class_destroy(qlvoice_class);
		unregister_chrdev(qlvoice_major, "qls3voice_cmd");
		return -ENOMEM;
	}
	qlvoice_input->name = "qls3voice_event";
	input_set_capability(qlvoice_input, EV_REL, 0);
	input_set_capability(qlvoice_input, EV_REL, 1);
	input_set_capability(qlvoice_input, EV_REL, 9);
	input_set_capability(qlvoice_input, EV_REL, 10);
	input_set_capability(qlvoice_input, EV_KEY, QL_VOICE_KEY_CODE);

	ret = input_register_device(qlvoice_input);
	if (ret) {
		pr_err("ql_voice: input_register_device failed %d\n", ret);
		input_free_device(qlvoice_input);
		qlvoice_input = NULL;
		device_destroy(qlvoice_class, MKDEV(qlvoice_major, 0));
		class_destroy(qlvoice_class);
		unregister_chrdev(qlvoice_major, "qls3voice_cmd");
		return ret;
	}

	INIT_DELAYED_WORK(&qlvoice_poll_work, qlvoice_poll_work_func);
	ret = QLSPI_Register_Isr(qlvoice_process_event);
	if (ret != QL_STATUS_OK) {
		pr_err("ql_voice: QLSPI_Register_Isr failed %d\n", ret);
		input_unregister_device(qlvoice_input);
		qlvoice_input = NULL;
		device_destroy(qlvoice_class, MKDEV(qlvoice_major, 0));
		class_destroy(qlvoice_class);
		unregister_chrdev(qlvoice_major, "qls3voice_cmd");
		return -EIO;
	}

	pr_info("ql_voice: /dev/qls3voice_cmd and qls3voice_event registered\n");
	return 0;
}
late_initcall(qlvoice_init);

MODULE_DESCRIPTION("h3000s QuickLogic ql_voice command/event device");
MODULE_LICENSE("GPL");
