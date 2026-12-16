# -*- coding: utf-8 -*-
# ********************************************************************
# ZYNTHIAN PROJECT: Zynthian Web Configurator
#
# Extra Packages handler
#
# Copyright (C) 2017-2026 Fernando Moyano <fernando@zynthian.org>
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

import os
import re
import sys
import time
import logging
import requests
import tornado.web
import urllib.parse
import oyaml as yaml
from pathlib import Path
from bs4 import BeautifulSoup
from subprocess import check_output, getoutput, STDOUT

from lib.zynthian_config_handler import ZynthianBasicHandler

# sys.path.append(os.environ.get('ZYNTHIAN_UI_DIR'))

# ------------------------------------------------------------------------------
# Basic Markdown for package descriptions (the same rules as the catalog page,
# index.html in zynthian-packages): each line is a paragraph, lines starting
# with "- " or "* " are list items, inline **bold**, *italic*, `code` and
# [text](url). HTML is passed through, and lines that start with a block tag
# (<p>, <ul>, <li>, ...) are not wrapped in a paragraph.
# ------------------------------------------------------------------------------

MD_BLOCK_TAG = re.compile(r"^</?(p|ul|ol|li|div|table|tr|td|th|h[1-6]|pre|blockquote|hr)\b", re.I)
MD_LIST_ITEM = re.compile(r"^[-*]\s+(.*)$")


def render_inline_markdown(text):
    codes = []

    def keep_code(m):
        codes.append(m.group(1))
        return f"\0{len(codes) - 1}\0"

    text = re.sub(r"`([^`]+)`", keep_code, text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(^|[^*\w])\*(?!\s)([^*]+?)\*(?!\w)", r"\1<i>\2</i>", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2" target="_blank">\1</a>', text)
    return re.sub(r"\0(\d+)\0", lambda m: f"<code>{codes[int(m.group(1))]}</code>", text)


def render_markdown(text):
    html = ""
    in_list = False
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue  # blank lines don't end a list (YAML double-quoted strings need them)
        item = MD_LIST_ITEM.match(line)
        if in_list and not item:
            html += "</ul>"
            in_list = False
        if item:
            if not in_list:
                html += "<ul>"
                in_list = True
            html += f"<li>{render_inline_markdown(item.group(1))}</li>"
        elif MD_BLOCK_TAG.match(line):
            html += line
        else:
            html += f"<p>{render_inline_markdown(line)}</p>"
    if in_list:
        html += "</ul>"
    return html


# ------------------------------------------------------------------------------
# Extra Packages Handler
# ------------------------------------------------------------------------------


class ExtraPacksHandler(ZynthianBasicHandler):
    data_dir = os.environ.get('ZYNTHIAN_DATA_DIR', "/zynthian/zynthian-data")
    my_data_dir = os.environ.get('ZYNTHIAN_MY_DATA_DIR', "/zynthian/zynthian-my-data")
    packages_dir = os.environ.get('ZYNTHIAN_DIR', "/zynthian") + "/zynthian-packages"
    installed_packages_dir = os.environ.get('ZYNTHIAN_CONFIG_DIR', "/zynthian/config") + "/packages"
    collections_dir = data_dir + "/collections"

    package_info_cache_fpath = "/tmp/package_info.yml"
    download_url_base = "https://os.zynthian.org/packages"

    pack_info = {}

    def prepare(self):
        super().prepare()
        force_reload = (self.request.headers.get("Cache-Control") == "no-cache")
        logging.debug(f"FORCE PACKAGE INFO RELOAD => {force_reload}")
        if force_reload and self.request.method == "GET" and self.current_user:
            # Forced page reload (Ctrl+F5, Ctrl+Shift+R...) by a logged-in user: get the latest package catalog first
            self.update_packages_repo()
        if force_reload or not self.get_cache_packages():
            self.get_packages()

    def update_packages_repo(self):
        """Update the package catalog (git pull in zynthian-packages). On failure (offline...) keep the local copy."""
        try:
            res = check_output(["git", "-C", self.packages_dir, "pull", "--ff-only"], stderr=STDOUT,
                               encoding="utf-8", timeout=30, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
            logging.info(f"Package catalog updated => {res.strip()}")
        except Exception as e:
            output = getattr(e, "output", None)
            logging.warning(f"Can't update the package catalog in '{self.packages_dir}' => {output.strip() if output else e}")

    @tornado.web.authenticated
    def get(self, errors=None):
        if errors:
            logging.error("ERROR: %s" % format(errors))

        try:
            active_tab = self.get_argument('ZYNTHIAN_ACTIVE_TAB')
        except:
            active_tab = "Soundfonts"

        config = {
            'packs': self.pack_info,
            'ZYNTHIAN_ACTIVE_TAB': active_tab
        }
        super().get("extra_packs.html", "Packages", config, errors)

    @tornado.web.authenticated
    def post(self):
        errors = None
        try:
            command = self.get_argument('COMMAND')
            pack_name = self.get_argument('PACKAGE')
        except:
            command = None
            pack_name = None
        if command == "INSTALL":
            try:
                errors = self.do_install_package(pack_name)
            except Exception as err:
                errors = f"Can't install package {pack_name}.\n{err}"
        elif command == "UNINSTALL":
            try:
                errors = self.do_uninstall_package(pack_name)
            except Exception as err:
                errors = f"Can't uninstall package {pack_name}.\n{err}"
        elif command == "UPDATE":
            try:
                errors = self.do_uninstall_package(pack_name)
                if not errors:
                    errors = self.do_install_package(pack_name)
            except Exception as err:
                errors = f"Can't update package {pack_name}.\n{err}"
        else:
            errors = f"Invalid command ({command})."

        if errors:
            logging.error(errors)

        self.get(errors)

    def get_pack_info(self, pack_name):
        for packs in self.pack_info.values():
            if pack_name in packs:
                return packs[pack_name]
        raise Exception(f"Unknown package '{pack_name}'.")

    def do_install_package(self, pack_name):
        errors = None
        try:
            logging.debug(f"Installing package '{pack_name}'...")
            info = self.get_pack_info(pack_name)
            #logging.debug(f"Package Info =>\n{info}")
            if "pack_url" in info and info["pack_url"]:
                # Download and uncompress package data to collections directory
                cmd = f"wget -q -O- \"{info['pack_url']}\" | tar -xJ -C \"{self.collections_dir}\""
                res = check_output(cmd, shell=True)
                logging.debug(f"Install Command => {cmd}")
                # Check installation and update cache
                if os.path.isdir(f"{self.collections_dir}/{pack_name}"):
                    info["installed"] = True
                    info["update"] = False
                    self.save_cache_packages()
                else:
                    raise Exception(f"Failed to download/unpack from '{info['pack_url']}'!")
                # Overwrite package info with fresh info from packages repository
                try:
                    pack_dpath = self.packages_dir + "/" + info['cat'] + "/" + pack_name
                    cmd = f"cp -a \"{pack_dpath}/info.yml\" \"{self.collections_dir}/{pack_name}\""
                    res = check_output(cmd, shell=True)
                    cmd = f"cp -a \"{pack_dpath}/Art\" \"{self.collections_dir}/{pack_name}\""
                    res = check_output(cmd, shell=True)
                except Exception as e:
                    logging.error(f"Can't update package info from repository => {e}")
            elif "pack_script" in info and info["pack_script"]:
                pack_script = info["pack_script"]
                cmd = f"bash \"{pack_script}\" install"
                res = getoutput(cmd)
                #logging.debug(f"Install Command => {cmd}")
                if getoutput(f"bash \"{pack_script}\" installed").split("\n")[0] == "installed":
                    info["installed"] = True
                    info["update"] = False
                    self.save_cache_packages()
                else:
                    raise Exception(f"Install script failed!")

            self.save_installed_package(info)
            self.restart_ui_flag = info['restart_ui']

        except Exception as e:
            errors = f"Error installing '{pack_name}' => {e}"

        return errors

    def do_uninstall_package(self, pack_name):
        errors = None
        try:
            logging.debug(f"Uninstalling package '{pack_name}'...")
            info = self.get_pack_info(pack_name)
            #logging.debug(f"Package Info =>\n{info}")
            if "pack_url" in info and info["pack_url"]:
                cmd = f"rm -rf \"{self.collections_dir}/{pack_name}\""
                res = getoutput(cmd)
                if os.path.isdir(f"{self.collections_dir}/{pack_name}"):
                    raise Exception(f"Can't uninstall package!")
                else:
                    info["installed"] = False
                    #self.save_cache_packages()
            elif "pack_script" in info and info["pack_script"]:
                pack_script = info["pack_script"]
                res = getoutput(f"bash \"{pack_script}\" uninstall")
                if getoutput(f"bash \"{pack_script}\" installed").split("\n")[0] == "installed":
                    raise Exception(f"Can't uninstall package!")
                else:
                    info["installed"] = False
                    self.save_cache_packages()

            self.remove_from_installed_packages(info['cat'], pack_name)
            self.restart_ui_flag = info['restart_ui']

        except Exception as e:
            errors = f"Error uninstalling '{pack_name}' => {e}"

        return errors

    def get_cache_packages(self):
        if os.path.isfile(self.package_info_cache_fpath):
            try:
                with open(self.package_info_cache_fpath, "r") as f:
                    yml = f.read()
                    self.pack_info = yaml.load(yml, Loader=yaml.SafeLoader)
                    return True
            except Exception as e:
                logging.error(e)
        return False

    def save_cache_packages(self):
        # Update cache when calling from the zynpack tool:
        if len(self.pack_info) == 1:
            one_pack_info = self.pack_info
            self.get_cache_packages()
            for cat in one_pack_info:
                for pack in one_pack_info[cat]:
                    # The cache may not have this category yet (e.g. written by a previous zynpack call)
                    self.pack_info.setdefault(cat, {})[pack] = one_pack_info[cat][pack]
        with open(self.package_info_cache_fpath, "w") as f:
            yaml.dump(self.pack_info, f)

    @staticmethod
    def version_key(version):
        """Sort key for package versions: numeric parts compared as numbers ("0.10" > "0.9"),
        trailing zeros ignored ("4.0" == "4"), an optional "v" prefix ignored, and a suffix
        ("1.0-beta", "1.0rc1") sorting before the plain release. None if it isn't a version."""
        m = re.fullmatch(r"[vV]?(\d+(?:\.\d+)*)(.*)", str(version).strip())
        if not m:
            return None
        release = [int(n) for n in m.group(1).split(".")]
        while len(release) > 1 and release[-1] == 0:
            release.pop()
        suffix = m.group(2).lstrip(".-_+~").lower()
        return tuple(release), suffix == "", suffix

    @classmethod
    def is_newer_version(cls, available, installed):
        """True if version 'available' is newer than version 'installed'."""
        akey = cls.version_key(available)
        ikey = cls.version_key(installed)
        if akey is None or ikey is None:
            # Not comparable as versions => any change is an update
            return str(available) != str(installed)
        return akey > ikey

    def check_update(self, info):
        installed_info_fpath = f"{self.installed_packages_dir}/{info['cat']}/{info['name']}/info.yml"
        if os.path.isfile(installed_info_fpath):
            try:
                with open(installed_info_fpath, "r") as f:
                    yml = f.read()
                    installed_info = yaml.load(yml, Loader=yaml.SafeLoader)
                    # Check version info
                    if 'version' in info:
                        if 'version' not in installed_info:
                            # Installed from a latest build, now there is a release => update
                            return True
                        return self.is_newer_version(info['version'], installed_info['version'])
                    # Else try calling script
                    elif 'pack_script' in info:
                        available_git_version = self.get_package_git_version(info)
                        if available_git_version:
                            if 'git_version' in installed_info and installed_info['git_version'] == available_git_version:
                                return False
                            else:
                                return True
                        else:
                            return False
            except Exception as e:
                logging.error(e)
        return False

    def get_package_git_version(self, info):
        if 'pack_script' in info:
            res = getoutput(f"bash \"{info['pack_script']}\" git_version").split("\n")[0]
            if res:
                info['git_version'] = res
                return res

    def save_installed_package(self, info):
        try:
            # Copy to installed packages dir
            dst = Path(f"{self.installed_packages_dir}/{info['cat']}")
            dst.mkdir(parents=True, exist_ok=True)
            cmd = f"cp -a \"{info['pack_dpath']}\" \"{dst}\""
            res = getoutput(cmd)

            # Add git version if needed
            if "git_version" not in info:
                self.get_package_git_version(info)

            # Save updated info.yml
            installed_info_fpath = f"{self.installed_packages_dir}/{info['cat']}/{info['name']}/info.yml"
            with open(installed_info_fpath, "w") as f:
                yaml.dump(info, f)
        except Exception as e:
            raise Exception(f"Can't save installed package info for '{info['cat']}/{info['name']}'! => {e}")

    def remove_from_installed_packages(self, cat, pack_name):
        try:
            cmd = f"rm -rf \"{self.installed_packages_dir}/{cat}/{pack_name}\""
            res = getoutput(cmd)
        except Exception as e:
            raise Exception(f"Can't remove '{cat}/{pack_name}' from installed packages! => {e}")

    def get_packages(self):
        self.pack_info = {}
        for item in sorted(Path(self.packages_dir).iterdir()):
            if item.is_dir() and item.name[0] != '.':
                res = self.get_packages_from_cat(item)
                if res:
                    # Order packages by title
                    pack_list = sorted(res.values(), key=lambda p: p['title'])
                    pack_dict = {}
                    for p in pack_list:
                        pack_dict[p['name']] = p
                    self.pack_info[item.name] = pack_dict
        # Save package info cache
        self.save_cache_packages()
        return self.pack_info

    def get_packages_from_cat(self, dpath):
        pack_info = {}
        for pack_dpath in dpath.iterdir():
            if not pack_dpath.is_dir():
                return None
            cat_name = dpath.name
            pack_name = pack_dpath.name
            # Ignore duplicates
            if pack_name in self.pack_info:
                continue
            info = self.get_package(cat_name, pack_name)
            if info:
                # Add to the list
                pack_info[pack_name] = info
        return pack_info

    def get_package(self, cat_name, pack_name):
        pack_dpath = Path(f"{self.packages_dir}/{cat_name}/{pack_name}")
        if not pack_dpath.is_dir():
            logging.error(f"Package dir not found at'{pack_dpath}'")
            return None

        # Get info from yaml file
        info_yml_fpath = f"{pack_dpath}/info.yml"
        try:
            with open(info_yml_fpath, "r", encoding="utf-8") as fd:
                yml_info = yaml.safe_load(fd)
        except FileNotFoundError:
            logging.error(f"Can't find YAML file '{info_yml_fpath}'.")
        except yaml.YAMLError as exc:
            logging.error(f"Can't parse YAML file '{info_yml_fpath}' => {exc}")

        pack_base_url = f"{self.download_url_base}/{cat_name}/{pack_name}"

        # Check installed packages dir
        if os.path.isdir(self.installed_packages_dir):
            if os.path.isdir(f"{self.installed_packages_dir}/{cat_name}/{pack_name}"):
                installed = True
            else:
                installed = False
        else:
            installed = None

        # Check for a package script ...
        pack_script = Path(f"{pack_dpath}/{pack_name}.sh")
        if pack_script.is_file():
            if "size" in yml_info:
                pack_size_text =  yml_info["size"]
            else:
                pack_size_text =  "unknown"
            if installed is None:
                # Check if it's installed by running the package script
                installed = (getoutput(f"bash \"{pack_script}\" installed").split("\n")[0] == "installed")
            pack_url = None
        else:
            # No package script
            pack_script = None
            pack_url = f"{pack_base_url}.tar.xz"

            # Get size from info file
            if "size" in yml_info:
                pack_size_text =  yml_info["size"]
            # Else check existance of package file => Get package size
            else:
                try:
                    res = requests.head(pack_url)
                except Exception as e:
                    logging.error(e)
                if res.status_code == 200:
                    # Get size by querying package tar.xz file
                    pack_size = int(res.headers["content-length"])
                    if pack_size < 1000:
                        logging.error(f"Package file for '{pack_name}' is too small ({pack_size}).")
                        return None
                    pack_size = pack_size/(1000000)
                    if pack_size < 1000:
                        pack_size_text = f"{round(pack_size)}MB"
                    else:
                        pack_size_text = f"{pack_size/1000:.1f}GB"
            if installed is None:
                # Check if it's installed by looking for the collection dir
                installed = os.path.isdir(f"{self.collections_dir}/{pack_name}")

        info = {
            "cat": cat_name,
            "name": pack_name,
            "title": pack_name,
            "author": "unknown",
            "license": "unknown",
            "image": "",
            "description": "",
            "description_extended": "",
            "content": "miscelanea",
            "size": pack_size_text,
            "source_url": "",
            "pack_dpath": str(pack_dpath),
            "pack_url": pack_url,
            "pack_script": str(pack_script),
            "restart_ui": False,
            "installed": installed,
        }
        # Complete package info
        if "title" in yml_info:
            info["title"] = yml_info["title"]
        if "author" in yml_info:
            info["author"] = yml_info["author"]
        if "license" in yml_info:
            info["license"] = yml_info["license"]
        if "description" in yml_info:
            parts = yml_info["description"].split("\n", 1)
            info["description"] = render_inline_markdown(parts[0])
            if len(parts) > 1 and parts[1].strip():
                info["description_extended"] = render_markdown(parts[1])
        if "source_url" in yml_info:
            info["source_url"] = yml_info["source_url"]
        if "icon" in yml_info:
            info["image"] = f"package_files/{cat_name}/{pack_name}/{yml_info['icon']}"
        if "content" in yml_info:
            info["content"] = yml_info['content']
        if "restart_ui" in yml_info:
            info["restart_ui"] = yml_info['restart_ui']
        if "version" in yml_info:
            info["version"] = yml_info['version']
        if installed:
            info["update"] = self.check_update(info)
        else:
            info["update"] = False
        return info

# *****************************************************************************
