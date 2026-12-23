// SPDX-FileCopyrightText: 2026 Piotr Krysik
// SPDX-License-Identifier: GPL-2.0-only
// lm3632_bl.c - backlight driver for the TI LM3632 of the LG Leon (H340n) on mainline.
// The register sequence comes from the factory driver of LG (drivers/media/platform/msm/camera_v2/sensor/flash/lm3632_bl.c):
//   init:       0x0C=0x00 (standby), 0x0D=0x10 (boost), 0x0E=0x14 (VSN 5.0 V), 0x0F=0x14 (VSP 5.0 V), 0x0C=0x01 (GPIO mode)
//   enable:     0x0A |= 0x11
//   brightness: 0x05 (8 bits, 0x05..0xFF; LG's device tree: default 0x9C, max 0xFF)
// The lcd_bl_en pin (GPIO 98) is "lcd-bl-en-gpios" in the device tree. The DSV pins (the panel's bias) are NOT touched:
// the panel is already powered, and GPIO 97/34 could switch it off for nothing.
// The driver provides /sys/class/backlight/lm3632 (Phosh and logind see it like any other backlight).
#include <linux/backlight.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/gpio/consumer.h>
#include <linux/delay.h>
#include <linux/err.h>

#define LM3632_REG_BL_CFG	0x00
#define LM3632_REG_BL_BRT	0x05
#define LM3632_REG_BL_EN	0x0A
#define LM3632_REG_MODE		0x0C
#define LM3632_REG_BOOST	0x0D
#define LM3632_REG_VSN		0x0E
#define LM3632_REG_VSP		0x0F

#define LM3632_BL_EN_BITS	0x11	/* from the factory driver: bl_ctrl |= 0x11 */
#define LM3632_BRT_DEFAULT	0x9C

struct lm3632_bl {
	struct i2c_client *client;
	struct backlight_device *bl;
	struct gpio_desc *bl_en;
};

static int lm3632_write(struct lm3632_bl *d, u8 reg, u8 val)
{
	int ret = i2c_smbus_write_byte_data(d->client, reg, val);
	if (ret < 0)
		dev_err(&d->client->dev, "write 0x%02x=0x%02x failed: %d\n", reg, val, ret);
	return ret;
}

static int lm3632_read(struct lm3632_bl *d, u8 reg)
{
	int ret = i2c_smbus_read_byte_data(d->client, reg);
	if (ret < 0)
		dev_err(&d->client->dev, "read 0x%02x failed: %d\n", reg, ret);
	return ret;
}

static int lm3632_hw_init(struct lm3632_bl *d)
{
	int mode = lm3632_read(d, LM3632_REG_MODE);

	if (mode < 0)
		return mode;
	if (mode & 0x01)		/* already in GPIO mode: the bias is set (e.g. by the bootloader) */
		return 0;

	lm3632_write(d, LM3632_REG_MODE, 0x00);		/* standby */
	lm3632_write(d, LM3632_REG_BOOST, 0x10);	/* boost 5.0 V */
	lm3632_write(d, LM3632_REG_VSN, 0x14);		/* VSN -5.0 V */
	lm3632_write(d, LM3632_REG_VSP, 0x14);		/* VSP  5.0 V */
	lm3632_write(d, LM3632_REG_MODE, 0x01);		/* GPIO mode */
	return 0;
}

static int lm3632_bl_update_status(struct backlight_device *bl)
{
	struct lm3632_bl *d = bl_get_data(bl);
	int val = bl->props.brightness;
	u8 brt;

	if (bl->props.power != FB_BLANK_UNBLANK || bl->props.state & BL_CORE_FBBLANK)
		val = 0;
	if (val < 0)
		val = 0;
	if (val > bl->props.max_brightness)
		val = bl->props.max_brightness;

	brt = val ? max_t(u8, val, 0x05) : 0;	/* LG: at least 0x05 while lit, 0 = off */
	return lm3632_write(d, LM3632_REG_BL_BRT, brt);
}

static const struct backlight_ops lm3632_bl_ops = {
	.update_status = lm3632_bl_update_status,
};

static int lm3632_bl_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct backlight_device *bl;
	struct backlight_properties props = { 0 };
	struct lm3632_bl *d;
	int en;

	d = devm_kzalloc(dev, sizeof(*d), GFP_KERNEL);
	if (!d)
		return -ENOMEM;
	d->client = client;

	d->bl_en = devm_gpiod_get_optional(dev, "lcd-bl-en", GPIOD_OUT_HIGH);
	if (IS_ERR(d->bl_en))
		return dev_err_probe(dev, PTR_ERR(d->bl_en), "gpio lcd-bl-en\n");

	if (lm3632_read(d, LM3632_REG_MODE) < 0)
		return -ENODEV;			/* the chip does not answer: nothing to drive */

	lm3632_hw_init(d);
	en = lm3632_read(d, LM3632_REG_BL_EN);
	if (en >= 0)
		lm3632_write(d, LM3632_REG_BL_EN, (u8)en | LM3632_BL_EN_BITS);

	props.type = BACKLIGHT_PLATFORM;
	props.max_brightness = 0xFF;
	props.brightness = LM3632_BRT_DEFAULT;
	bl = devm_backlight_device_register(dev, "lm3632", dev, d, &lm3632_bl_ops, &props);
	if (IS_ERR(bl))
		return dev_err_probe(dev, PTR_ERR(bl), "backlight\n");
	d->bl = bl;
	backlight_update_status(bl);

	dev_info(dev, "LM3632: backlight ready (brightness %d/255)\n", props.brightness);
	return 0;
}

static const struct of_device_id lm3632_bl_of[] = {
	{ .compatible = "ti,lm3632-bl" },
	{ }
};
MODULE_DEVICE_TABLE(of, lm3632_bl_of);

static struct i2c_driver lm3632_bl_driver = {
	.driver = {
		.name = "lm3632-bl",
		.of_match_table = lm3632_bl_of,
	},
	.probe = lm3632_bl_probe,
};
module_i2c_driver(lm3632_bl_driver);

MODULE_DESCRIPTION("Backlight driver for TI LM3632 (LG Leon H340n)");
MODULE_LICENSE("GPL");
