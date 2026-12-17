# -*- coding: utf-8 -*-
# ********************************************************************
# ZYNTHIAN PROJECT: Zynthian Web Configurator
#
# Dashboard Handler
#
# Copyright (C) 2018 Fernando Moyano <jofemodo@zynthian.org>
#
# ********************************************************************
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License as
# published by the Free Software Foundation; either version 2 of
# the License, or any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# For a full copy of the GNU General Public License see the LICENSE.txt file.
#
# ********************************************************************

import zynconf
import os
import re
import glob
import sys
import logging
import tornado.web
from distutils import util
from subprocess import check_output, DEVNULL
from lib.zynthian_config_handler import ZynthianBasicHandler

sys.path.append(os.environ.get('ZYNTHIAN_UI_DIR'))

# ------------------------------------------------------------------------------
# Dashboard Handler
# ------------------------------------------------------------------------------


class DashboardHandler(ZynthianBasicHandler):

    @tornado.web.authenticated
    def get(self):
        # Get git info
        git_info_zyncoder = self.get_git_info("/zynthian/zyncoder")
        git_info_ui = self.get_git_info("/zynthian/zynthian-ui")
        git_info_sys = self.get_git_info("/zynthian/zynthian-sys")
        git_info_webconf = self.get_git_info("/zynthian/zynthian-webconf")
        git_info_data = self.get_git_info("/zynthian/zynthian-data")
        git_info_help = self.get_git_info("/zynthian/zynthian-help")

        # Get dir paths from config vars
        data_dir = os.environ.get('ZYNTHIAN_DATA_DIR', "/zynthian/zynthian-data")
        my_data_dir = os.environ.get('ZYNTHIAN_MY_DATA_DIR', "/zynthian/zynthian-my-data")

        # Get Memory & SD Card info
        ram_info = self.get_ram_info()
        root_info = self.get_root_info()

        # get I2C chips info
        i2c_chips = self.get_i2c_chips()
        if len(i2c_chips) > 0:
            i2c_info = ", ".join(map(str, i2c_chips))
        else:
            i2c_info = "Not detected"

        config = {
            'HARDWARE': {
                # 'icon': 'glyphicon glyphicon-wrench',
                'icon': 'glyphicon glyphicon-cog',
                        'info': {
                            'RBPI_VERSION': {
                                'title': self.get_cpu_info()
                            },
                            'SOUNDCARD_NAME': {
                                'title': 'Audio',
                                'value': os.environ.get('SOUNDCARD_NAME'),
                                'url': "/hw-audio"
                            },
                            'DISPLAY_NAME': {
                                'title': 'Display',
                                'value': os.environ.get('DISPLAY_NAME'),
                                'url': "/hw-display"
                            },
                            'WIRING_LAYOUT': {
                                'title': 'Wiring',
                                'value': os.environ.get('ZYNTHIAN_WIRING_LAYOUT'),
                                'url': "/hw-wiring"
                            },
                            'I2C_CHIPS': {
                                'title': 'I2C',
                                'value': i2c_info,
                                'url': "/hw-wiring"
                            }
                        }
            },
            'SYSTEM': {
                # 'icon': 'glyphicon glyphicon-dashboard',
                'icon': 'glyphicon glyphicon-tasks',
                        'info': {
                            'OS_INFO': {
                                'title': self.get_os_info()
                            },
                            'BUILD_DATE': {
                                'title': 'Build Date',
                                'value': self.get_build_info()['Timestamp']
                            },
                            'RAM': {
                                'title': 'Memory',
                                'value': f"{ram_info['usage']} ({ram_info['used']}/{ram_info['total']})"
                            },
                            'STORAGE': {
                                'title': 'Internal Storage',
                                'value': f"{root_info['usage']} ({root_info['used']}/{root_info['total']} {root_info['fs']})"
                            },
                            'TEMPERATURE': {
                                'title': 'Temperature',
                                'value': self.get_temperature()
                            },
                            'OVERCLOCKING': {
                                'title': 'Overclock',
                                'value': os.environ.get('ZYNTHIAN_OVERCLOCKING', 'Disabled'),
                                'url': "/hw-options"
                            }
                        }
            },
            'MIDI & UI': {
                'icon': 'glyphicon glyphicon-music',
                'info': {
                    'FINE_TUNING': {
                        'title': 'Tuning',
                        'value': f"{os.environ.get('ZYNTHIAN_MIDI_FINE_TUNING', '440')} Hz",
                        'url': "/ui-midi-options"
                    },
                    'MASTER_CHANNEL': {
                        'title': 'Master Channel',
                        'value': self.get_midi_master_chan(),
                        'url': "/ui-midi-options"
                    },
                    'PRELOAD_PRESETS': {
                        'title': 'Preload Presets',
                        'value': self.bool2onoff(os.environ.get('ZYNTHIAN_UI_PRESET_PRELOAD', '1')),
                        'url': "/ui-midi-options"
                    },
                    'ZS3_SUBSNAPSHOTS': {
                        'title': 'ZS3 (SubSnapShots)',
                        'value': self.bool2onoff(os.environ.get('ZYNTHIAN_MIDI_PROG_CHANGE_ZS3', '1')),
                        'url': "/ui-midi-options"
                    },
                    'POWER_SAVE_DELAY': {
                        'title': 'Power Save',
                        'value': f"{os.environ.get('ZYNTHIAN_UI_POWER_SAVE_MINUTES', '60')} minutes",
                        'url': "/ui-options"
                    },
                    'AUDIO_LEVELS_SNAPSHOT': {
                        'title': 'Audio Levels on Snapshots',
                        'value': self.bool2onoff(os.environ.get('ZYNTHIAN_UI_SNAPSHOT_MIXER_SETTINGS', '0')),
                        'url': "/ui-options"
                    }
                }
            },
            'SOFTWARE': {
                'icon': 'glyphicon glyphicon-random',
                'info': {
                    'ZYNCODER': {
                        'title': 'zyncoder',
                        'value': f"{git_info_zyncoder['branch']} ({git_info_zyncoder['gitid'][0:7]}) {'Update available' if git_info_zyncoder['update'] == '1' else ''}",
                        'url': f"https://github.com/zynthian/zyncoder/commit/{git_info_zyncoder['gitid']}"
                    },
                    'UI': {
                        'title': 'zynthian-ui',
                        'value': f"{git_info_ui['branch']} ({git_info_ui['gitid'][0:7]}) {'Update available' if git_info_ui['update'] == '1' else ''}",
                        'url': f"https://github.com/zynthian/zynthian-ui/commit/{git_info_ui['gitid']}"
                    },
                    'SYS': {
                        'title': 'zynthian-sys',
                        'value': f"{git_info_sys['branch']} ({git_info_sys['gitid'][0:7]}) {'Update available' if git_info_sys['update'] == '1' else ''}",
                        'url': f"https://github.com/zynthian/zynthian-sys/commit/{git_info_sys['gitid']}"
                    },
                    'DATA': {
                        'title': 'zynthian-data',
                        'value': f"{git_info_data['branch']} ({git_info_data['gitid'][0:7]}) {'Update available' if git_info_data['update'] == '1' else ''}",
                        'url': f"https://github.com/zynthian/zynthian-data/commit/{git_info_data['gitid']}"
                    },
                    'WEBCONF': {
                        'title': 'zynthian-webconf',
                        'value': f"{git_info_webconf['branch']} ({git_info_webconf['gitid'][0:7]}) {'Update available' if git_info_webconf['update'] == '1' else ''}",
                        'url': f"https://github.com/zynthian/zynthian-webconf/commit/{git_info_webconf['gitid']}"
                    },
                    'HELP': {
                        'title': 'zynthian-help',
                        'value': f"{git_info_help['branch']} ({git_info_help['gitid'][0:7]}) {'Update available' if git_info_help['update'] == '1' else ''}",
                        'url': f"https://github.com/zynthian/zynthian-help/commit/{git_info_help['gitid']}"
                    }

                }
            },
            'LIBRARY': {
                'icon': 'glyphicon glyphicon-book',
                'info': {
                    'SNAPSHOTS': {
                        'title': 'Snapshots',
                        'value': str(self.get_num_of_files(my_data_dir + "/snapshots")),
                        'url': "/lib-snapshot"
                    },
                    'USER_PRESETS': {
                        'title': 'User Presets',
                        'value': str(self.get_num_of_presets(my_data_dir + "/presets")),
                        'url': "/lib-presets"
                    },
                    'PACKAGES': {
                        'title': 'Packages',
                        'value': str(self.get_num_of_installed_packages()),
                        'url': "/lib-extra-packs"
                    },
                    'USER_SOUNDFONTS': {
                        'title': 'Soundfonts',
                        'value': str(self.get_num_of_files(data_dir + "/soundfonts", "*.sf?") + self.get_num_of_files(my_data_dir + "/soundfonts", "*.sf?")),
                        'url': "/lib-presets"
                    },
                    'AUDIO_CAPTURES': {
                        'title': 'Audio Captures',
                        'value': str(self.get_num_of_files(my_data_dir + "/capture", "*.wav")),
                        'url': "/lib-captures"
                    },
                    'MIDI_CAPTURES': {
                        'title': 'MIDI Captures',
                        'value': str(self.get_num_of_files(my_data_dir + "/capture", "*.mid")),
                        'url': "/lib-captures"
                    }
                }
            },
            'NETWORK': {
                'icon': 'glyphicon glyphicon-link',
                'info': {
                    'HOSTNAME': {
                        'title': 'Hostname',
                        'value': self.get_host_name(),
                        'url': "/sys-security"
                    },
                    'WIFI': {
                        'title': 'Wifi',
                        'value': zynconf.get_nwdev_status_string("wlan0"),
                        # 'url': "/sys-wifi"
                    },
                    'IP': {
                        'title': 'IP',
                        'value': self.get_ip(),
                        # 'url': "/sys-wifi"
                    },
                    'VNC': {
                        'title': 'VNC',
                        'value': self.bool2onoff(os.environ.get('ZYNTHIAN_VNCSERVER_ENABLED', '0')),
                        'url': "/ui-options"
                    },
                    'MIDI': {
                        'title': 'MIDI Services',
                        'value': self.get_midi_network_services()
                    },
                    'BLUETOOTH': {
                        'title': 'Bluetooth',
                        'value': self.get_bluetooth_status()
                    }
                }
            }
        }

        if len(i2c_chips) <= 2:
            config['HARDWARE']['info']['CUSTOM_WIRING_PROFILE'] = {
                'title': "Profile",
                'value': os.environ.get('ZYNTHIAN_WIRING_LAYOUT_CUSTOM_PROFILE', ''),
                'url': "/hw-wiring"
            }

        ex_data_basedir = os.environ.get('ZYNTHIAN_EX_DATA_DIR', "/media/root")
        ex_data_dirs = zynconf.get_external_storage_dirs(ex_data_basedir)
        for exdir in ex_data_dirs:
            media_info = self.get_media_info(exdir)
            if media_info:
                dname = os.path.basename(exdir)
                config['SYSTEM']['info']['MEDIA_' + dname] = {
                    'title': "USB/" + dname,
                    'value': f"{media_info['usage']} ({media_info['used']}/{media_info['total']} {media_info['fs']})",
                    'url': "/lib-captures"
                }

        if self.is_service_active("touchosc2midi"):
            config['NETWORK']['info']['TOUCHOSC'] = {
                'title': 'TouchOSC',
                'value': 'on',
                'url': "/ui-midi-options"
            }

        super().get("dashboard_block.html", "Dashboard", config, None)

    @staticmethod
    def get_git_info(path, check_updates=False):
        branch = check_output(f"cd {path}; git branch | grep '*'", shell=True).decode()[2:-1]
        gitid = check_output(f"cd {path}; git rev-parse HEAD", shell=True).decode()[:-1]
        if check_updates:
            update = check_output(f"cd {path}; git remote update; git status --porcelain -bs | grep behind | wc -l", shell=True).decode()
        else:
            update = None
        return {"branch": branch, "gitid": gitid, "update": update}

    @staticmethod
    def get_host_name():
        with open("/etc/hostname") as f:
            hostname = f.readline()
            return hostname

    @staticmethod
    def get_cpu_info():
        res = os.environ.get('RBPI_VERSION')
        if res.startswith("Unknown"):
            res = os.environ.get('MACHINE_HW_NAME', "Unknown")
            virtu = os.environ.get('VIRTUALIZATION', "")
            if virtu:
                res = virtu.upper() + " @ " + res
            else:
                res = "CPU " + res
        return res

    @staticmethod
    def get_os_info():
        return check_output("lsb_release -ds", shell=True).decode()

    @staticmethod
    def get_build_info():
        info = {}
        try:
            zynthian_dir = os.environ.get('ZYNTHIAN_DIR', "/zynthian")
            with open(zynthian_dir + "/build_info.txt", 'r') as f:
                rows = f.read().split("\n")
                f.close()
                for row in rows:
                    try:
                        k, v = row.split(": ")
                        info[k] = v
                        logging.debug(f"Build info => {k}: {v}")
                    except:
                        pass
        except Exception as e:
            logging.warning(f"Can't get build info! => {e}")
            info['Timestamp'] = '???'

        return info

    @staticmethod
    def get_ip():
        # out=check_output("hostname -I | cut -f1 -d' '", shell=True).decode()
        ips = []
        for ip in check_output("hostname -I", shell=True).decode().split(" "):
            # Filter ip6 addresses
            if '.' in ip:
                ips.append(ip)
        return " ".join(ips)

    @staticmethod
    def get_i2c_chips():
        res = []
        try:
            out = check_output("i2cdetect -y 1", shell=True).decode().split("\n")
        except:
            out = ""
        if len(out) > 3:
            for i in range(1, 8):
                for adr in out[i][4:].split(" "):
                    try:
                        adr = int(adr, 16)
                        if 0x20 <= adr <= 0x27:
                            out1 = check_output(
                                "i2cget -y 1 {} 0x01".format(adr), shell=True).decode().strip()
                            out2 = check_output(
                                "i2cget -y 1 {} 0x10".format(adr), shell=True).decode().strip()
                            if out1 == '0x00' and out2 == '0x00':
                                res.append("MCP23008@0x{:02X}".format(adr))
                            else:
                                res.append("MCP23017@0x{:02X}".format(adr))
                        elif 0x48 <= adr <= 0x4B:
                            res.append("ADS1115@0x{:02X}".format(adr))
                        elif 0x61 <= adr <= 0x67:
                            res.append("MCP4728@0x{:02X}".format(adr))
                    except:
                        pass
        return res

    @staticmethod
    def get_ram_info():
        out = check_output("free -m | grep 'Mem'", shell=True).decode()
        parts = re.split(r'\s+', out)
        return {'total': parts[1]+"M", 'used': parts[2]+"M", 'free': parts[3]+"M", 'usage': "{}%".format(int(100*float(parts[2])/float(parts[1])))}

    @staticmethod
    def get_temperature():
        try:
            return check_output("vcgencmd measure_temp", shell=True).decode()[5:-3] + "ºC"
        except:
            return "???"

    @staticmethod
    def get_volume_info(volume=None):
        if volume is None:
            volume = "/dev/mmcblk0p2\\|/dev/md0\\|/dev/root"
        try:
            out = check_output(f"df -hT | grep '{volume}'", shell=True).decode()
            parts = re.split(r'\s+', out)
            return {'fs': parts[1], 'total': parts[2], 'used': parts[3], 'free': parts[4], 'usage': parts[5]}
        except:
            return {'fs': 'NA', 'total': 'NA', 'used': 'NA', 'free': 'NA', 'usage': 'NA'}

    @staticmethod
    def get_root_device():
        return check_output("findmnt -n -o SOURCE / | cut -d'[' -f1", encoding="utf-8", shell=True).strip()

    @staticmethod
    def get_root_info():
        return DashboardHandler.get_volume_info(DashboardHandler.get_root_device())

    @staticmethod
    def get_media_info(mpath="/media/usb0"):
        try:
            out = check_output(f"mountpoint '{mpath}'", shell=True).decode()
            if out.startswith(f"{mpath} is a mountpoint"):
                return DashboardHandler.get_volume_info(mpath)
            else:
                return None
        except Exception as e:
            # logging.error("Can't get info for '{}' => {}".format(mpath,e))
            pass

    @staticmethod
    def get_num_of_files(path, pattern=None):
        if pattern:
            pattern = f"-name \"{pattern}\""
        else:
            pattern = ""
        try:
            n = int(check_output(f"find {path} -type f -follow {pattern} -not -path '*/.*' -not -name '.*' | wc -l", shell=True, stderr=DEVNULL).decode())
        except Exception as e:
            logging.error(f"Can't get num of files for '{path}' => {e}")
            n = 0
        return n

    @staticmethod
    def get_num_of_dirs(path):
        try:
            n = int(check_output(f"ls {path} -1 | wc -l", shell=True, stderr=DEVNULL).decode())
        except Exception as e:
            logging.error(f"Can't get num of dirs for '{path}' => {e}")
            n = 0
        return n

    @staticmethod
    def get_num_of_installed_packages():
        # Installed packages are recorded in $ZYNTHIAN_CONFIG_DIR/packages/<category>/<package>/info.yml
        packages_dir = os.environ.get('ZYNTHIAN_CONFIG_DIR', "/zynthian/config") + "/packages"
        try:
            return len(glob.glob(f"{glob.escape(packages_dir)}/*/*/info.yml"))
        except Exception as e:
            logging.error(f"Can't get num of installed packages => {e}")
            return 0

    # This should be reviewed and updated => It's not used currently!'
    @staticmethod
    def get_num_of_presets(path):
        # LV2 presets
        n1 = int(check_output(f"find {path}/lv2 -type f -prune -name manifest.ttl | wc -l", shell=True).decode())
        logging.debug(f"LV2 presets => {n1}")
        # Pianoteq presets
        n2 = int(check_output(f"find {path}/pianoteq -type f -prune | wc -l", shell=True).decode())
        logging.debug(f"Pianoteq presets => {n2}")
        # Puredata presets
        n3 = int(check_output(f"find {path}/puredata/*/* -type d -prune | wc -l", shell=True, stderr=DEVNULL).decode())
        logging.debug(f"Puredata presets => {n3}")
        # ZynAddSubFX presets
        n4 = int(check_output(f"find {path}/zynaddsubfx -type f -name *.xiz | wc -l", shell=True).decode())
        logging.debug(f"ZynAddSubFX presets => {n4}")
        return n1 + n2 + n3 + n4

    @staticmethod
    def get_midi_master_chan():
        mmc = os.environ.get('ZYNTHIAN_MIDI_MASTER_CHANNEL', "16")
        if int(mmc) == 0:
            return "Off"
        else:
            return mmc

    @staticmethod
    def get_midi_network_services():
        res = []
        if DashboardHandler.is_service_active("jacknetumpd"):
            res.append("MIDI 2.0")
        if DashboardHandler.is_service_active("jackrtpmidid"):
            res.append("RTP")
        if DashboardHandler.is_service_active("qmidinet"):
            res.append("QMidiNet")
        return ", ".join(res)

    @staticmethod
    def get_bluetooth_status():
        return DashboardHandler.bool2onoff(os.environ.get('ZYNTHIAN_MIDI_BLE_ENABLED', "0"))

    @staticmethod
    def is_service_active(service):
        cmd = f"systemctl is-active {service}"
        try:
            result = check_output(cmd, shell=True).decode('utf-8', 'ignore')
        except Exception as e:
            result = f"ERROR: {e}"
        # print("Is service "+str(service)+" active? => "+str(result))
        if result.strip() == 'active':
            return True
        else:
            return False

    @staticmethod
    def bool2onoff(b):
        if (isinstance(b, str) and util.strtobool(b)) or (isinstance(b, bool) and b):
            return "On"
        else:
            return "Off"
