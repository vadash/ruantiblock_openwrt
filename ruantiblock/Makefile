#
# (с) 2025 gSpot (https://github.com/gSpotx2f/ruantiblock_openwrt)
#

include $(TOPDIR)/rules.mk

PKG_NAME:=ruantiblock
PKG_VERSION:=3.0.0
PKG_RELEASE:=1
PKG_MAINTAINER:=gSpot <https://github.com/gSpotx2f/ruantiblock_openwrt>

include $(INCLUDE_DIR)/package.mk

define Package/$(PKG_NAME)
  SECTION:=net
  CATEGORY:=Network
  TITLE:=Ruantiblock
  URL:=https://github.com/gSpotx2f/ruantiblock_openwrt
  PKGARCH:=all
  DEPENDS:=+dnsmasq-full +kmod-nft-tproxy +ca-bundle
endef

define Package/$(PKG_NAME)/description
endef

define Package/$(PKG_NAME)/conffiles
/etc/config/ruantiblock
/etc/ruantiblock/bypass_entries
/etc/ruantiblock/user_entries
endef

define Build/Configure
endef

define Build/Compile
endef

define Package/$(PKG_NAME)/install
	$(INSTALL_DIR) $(1)/etc/config
	$(INSTALL_CONF) ./files/etc/config/ruantiblock $(1)/etc/config/ruantiblock
	$(INSTALL_DIR) $(1)/etc/init.d
	$(INSTALL_BIN) ./files/etc/init.d/ruantiblock $(1)/etc/init.d/ruantiblock
	$(INSTALL_BIN) ./files/etc/init.d/ruantiblock-bootguard $(1)/etc/init.d/ruantiblock-bootguard
	$(INSTALL_DIR) $(1)/etc/hotplug.d/iface
	$(INSTALL_BIN) ./files/etc/hotplug.d/iface/40-ruantiblock $(1)/etc/hotplug.d/iface/40-ruantiblock
	$(INSTALL_DIR) $(1)/etc/ruantiblock
	$(INSTALL_DATA) ./files/etc/ruantiblock/bypass_entries $(1)/etc/ruantiblock/bypass_entries
	$(INSTALL_CONF) ./files/etc/ruantiblock/user_entries $(1)/etc/ruantiblock/user_entries
	$(INSTALL_DIR) $(1)/usr/share/ruantiblock
	$(INSTALL_DATA) ./files/usr/share/ruantiblock/blacklist_sources $(1)/usr/share/ruantiblock/blacklist_sources
	$(INSTALL_DATA) ./files/usr/share/ruantiblock/config_script $(1)/usr/share/ruantiblock/config_script
	$(INSTALL_DATA) ./files/usr/share/ruantiblock/info_output $(1)/usr/share/ruantiblock/info_output
	$(INSTALL_DATA) ./files/usr/share/ruantiblock/nft_functions $(1)/usr/share/ruantiblock/nft_functions
	$(INSTALL_DIR) $(1)/usr/libexec/ruantiblock
	$(INSTALL_BIN) ./files/usr/libexec/ruantiblock/ruab_migrate $(1)/usr/libexec/ruantiblock/ruab_migrate
	$(INSTALL_BIN) ./files/usr/libexec/ruantiblock/ruab_list_cache $(1)/usr/libexec/ruantiblock/ruab_list_cache
	$(INSTALL_BIN) ./files/usr/libexec/ruantiblock/ruab_parser_user_entries $(1)/usr/libexec/ruantiblock/ruab_parser_user_entries
	$(INSTALL_DATA) ./files/usr/libexec/ruantiblock/ruab_download $(1)/usr/libexec/ruantiblock/ruab_download
	$(INSTALL_DATA) ./files/usr/libexec/ruantiblock/ruab_ipv4.awk $(1)/usr/libexec/ruantiblock/ruab_ipv4.awk
	$(INSTALL_DIR) $(1)/lib/upgrade/keep.d
	$(INSTALL_DATA) ./files/lib/upgrade/keep.d/ruantiblock $(1)/lib/upgrade/keep.d/ruantiblock
	$(INSTALL_DIR) $(1)/usr/bin
	$(INSTALL_BIN) ./files/usr/bin/ruantiblock $(1)/usr/bin/ruantiblock
endef

define Package/$(PKG_NAME)/preinst
#!/bin/sh

PREFIX="$${PREFIX:-}"
FILE_MAIN_SCRIPT="$${PREFIX}/usr/bin/ruantiblock"
FILE_INIT_SCRIPT="$${PREFIX}/etc/init.d/ruantiblock"
STATE_FILE="$${PREFIX}/tmp/ruantiblock.opkg-state"

[ -z "$$IPKG_INSTROOT" ] || exit 0
rm -f "$$STATE_FILE"
if [ "$$1" = "upgrade" ]; then
	ENABLED=0
	RUNNING=0
	if [ -x "$$FILE_INIT_SCRIPT" ] && "$$FILE_INIT_SCRIPT" enabled >/dev/null 2>&1; then
		ENABLED=1
	fi
	if [ -x "$$FILE_MAIN_SCRIPT" ]; then
		STATUS="$$("$$FILE_MAIN_SCRIPT" raw-status 2>/dev/null)"
		case "$$STATUS" in
			0|3|4) RUNNING=1 ;;
		esac
	fi
	# The v2 default_prerm already stopped the service before this hook.
	case "$$2" in 2.*) RUNNING=$$ENABLED ;; esac
	if ! RUAB_ROOT="$$PREFIX" sh -s prepare <<'RUAB_MIGRATION'
ipv4_check='$(file <./files/usr/libexec/ruantiblock/ruab_ipv4.awk)'
$(file <./files/usr/libexec/ruantiblock/ruab_migrate)
RUAB_MIGRATION
	then
		case "$$2:$$RUNNING" in 2.*:1) "$$FILE_INIT_SCRIPT" start ;; esac
		exit 1
	fi
	printf '%s\n%s\n' "$$ENABLED" "$$RUNNING" > "$$STATE_FILE" || exit 1
	if [ -x "$$FILE_MAIN_SCRIPT" ]; then
		if [ -d "$${PREFIX}/tmp/ruantiblock-migrate" ] || [ ! -f "$${PREFIX}/etc/config/ruantiblock" ]; then
			"$$FILE_MAIN_SCRIPT" destroy || exit 1
		elif [ "$$RUNNING" = 1 ]; then
			"$$FILE_MAIN_SCRIPT" stop || exit 1
		fi
	fi
fi

exit 0
endef

define Package/$(PKG_NAME)/prerm
#!/bin/sh

PREFIX="$${PREFIX:-}"
FILE_MAIN_SCRIPT="$${PREFIX}/usr/bin/ruantiblock"
FILE_INIT_SCRIPT="$${PREFIX}/etc/init.d/ruantiblock"
FILE_BOOTGUARD_SCRIPT="$${PREFIX}/etc/init.d/ruantiblock-bootguard"
CRONTAB_FILE="$${PREFIX}/etc/crontabs/root"
CRON_INIT_SCRIPT="$${PREFIX}/etc/init.d/cron"

[ -z "$$IPKG_INSTROOT" ] || exit 0
if [ "$$2" = "remove" ]; then
	[ -x "$$FILE_MAIN_SCRIPT" ] && "$$FILE_MAIN_SCRIPT" destroy
	rm -rf "$${PREFIX}/etc/ruantiblock/cache"
	[ -x "$$FILE_BOOTGUARD_SCRIPT" ] && "$$FILE_BOOTGUARD_SCRIPT" stop >/dev/null 2>&1
	[ -x "$$FILE_BOOTGUARD_SCRIPT" ] && "$$FILE_BOOTGUARD_SCRIPT" disable
	[ -x "$$FILE_INIT_SCRIPT" ] && "$$FILE_INIT_SCRIPT" disable
	if [ -f "$$CRONTAB_FILE" ]; then
		awk -v FILE_MAIN_SCRIPT="/usr/bin/ruantiblock" '$$0 !~ FILE_MAIN_SCRIPT {
			print $$0;
		}' "$$CRONTAB_FILE" > "$${CRONTAB_FILE}.tmp" && mv -f "$${CRONTAB_FILE}.tmp" "$$CRONTAB_FILE"
	fi
	[ -x "$$CRON_INIT_SCRIPT" ] && "$$CRON_INIT_SCRIPT" restart
fi

exit 0
endef

define Package/$(PKG_NAME)/postinst
#!/bin/sh

PREFIX="$${PREFIX:-}"
FILE_INIT_SCRIPT="$${PREFIX}/etc/init.d/ruantiblock"
FILE_BOOTGUARD_SCRIPT="$${PREFIX}/etc/init.d/ruantiblock-bootguard"
STATE_FILE="$${PREFIX}/tmp/ruantiblock.opkg-state"

[ -z "$$IPKG_INSTROOT" ] || exit 0
# default_postinst passes the wrapper path first and runs init actions again after this subshell.
unset PKG_UPGRADE
if [ "$$2" = "configure" ] && [ -f "$$STATE_FILE" ]; then
	if [ -d "$${PREFIX}/tmp/ruantiblock-migrate" ]; then
		RUAB_ROOT="$$PREFIX" sh "$${PREFIX}/usr/libexec/ruantiblock/ruab_migrate" commit || exit 1
	fi
	ENABLED=0
	RUNNING=0
	{
		read -r ENABLED
		read -r RUNNING
	} < "$$STATE_FILE"
	if [ "$$ENABLED" = "1" ] && [ -x "$$FILE_INIT_SCRIPT" ]; then
		"$$FILE_INIT_SCRIPT" enable || exit 1
		if [ -x "$$FILE_BOOTGUARD_SCRIPT" ]; then
			"$$FILE_BOOTGUARD_SCRIPT" enable || exit 1
		fi
	fi
	if [ "$$RUNNING" = "1" ] && [ -x "$$FILE_INIT_SCRIPT" ]; then
		"$$FILE_INIT_SCRIPT" start || exit 1
	fi
fi
rm -f "$$STATE_FILE"

exit 0
endef

$(eval $(call BuildPackage,$(PKG_NAME)))
