#	This program is free software: you can redistribute it and/or modify
#	it under the terms of the GNU General Public License as published by
#	the Free Software Foundation, either version 3 of the License, or
#	(at your option) any later version.
#
#	This program is distributed in the hope that it will be useful,
#	but WITHOUT ANY WARRANTY; without even the implied warranty of
#	MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#	GNU General Public License for more details.
#
#	For more information on the GNU General Public License see:
#	<http://www.gnu.org/licenses/>.
#
# Persistent cache for the values the movie list needs from the sidecar files
# (.meta, .eit, .cuts) of a recording. An entry is only used as long as size and
# mtime of the recording and its sidecar files are unchanged. These come from stat(),
# which network file systems usually answer from the directory listing, while
# opening the sidecar files costs several network round trips per recording.

import json
import os
from time import time

from Components.config import config

from .EMCTasker import emcDebugOut

CACHE_FILE = "/etc/enigma2/emc-metacache.json"
CACHE_VERSION = 1
SIDECARS = (".meta", ".cuts")  # appended to the file name
MIN_AGE = 120  # seconds, younger files may still be recording
VALUE_TYPES = (str, int, float)


class CachedServiceInfo:
	"""Stands in for ServiceInfo while the list is built. Anything that is not
	cached is delegated to the real object, which is only created on demand."""

	def __init__(self, cache, service, path, realInfo):
		self.cache = cache
		self.service = service
		self.path = path
		self.realInfo = realInfo
		self.real = None
		self.signature, values = cache.lookup(path)
		self.values = dict(values)

	def __getReal(self):
		if self.real is None:
			self.real = self.realInfo(self.service)
		return self.real

	def __value(self, key, getter):
		if key in self.values:
			return self.values[key]
		real = self.__getReal()
		if not real:
			return None
		value = getter(real)
		if isinstance(value, VALUE_TYPES):
			self.values[key] = value
			self.cache.store(self.path, self.signature, self.values)
		return value

	def getName(self, service):
		return self.__value("name", lambda info: info.getName(service)) or ""

	def getLength(self, service):
		return self.__value("length", lambda info: info.getLength(service)) or 0

	def getInfo(self, service, type):
		return self.__value(f"info{int(type)}", lambda info: info.getInfo(service, type)) or 0

	def getInfoString(self, service, type):
		return self.__value(f"string{int(type)}", lambda info: info.getInfoString(service, type)) or ""

	def getEvent(self, service, *args):
		real = self.__getReal()
		return real and real.getEvent(service, *args)


class EMCMetaCache:
	def __init__(self):
		self.entries = None
		self.dirty = False

	def __load(self):
		self.entries = {}
		try:
			with open(CACHE_FILE, encoding="utf-8") as fd:
				data = json.load(fd)
			if data.get("version") == CACHE_VERSION and isinstance(data.get("entries"), dict):
				self.entries = data["entries"]
		except FileNotFoundError:
			pass
		except Exception as ex:
			emcDebugOut(f"[EMCMetaCache] load: {ex}")

	def __signature(self, path):
		try:
			st = os.stat(path)
		except OSError:
			return None
		if time() - st.st_mtime < MIN_AGE:
			return None
		# The length depends on this setting, see ServiceEvent.__getDuration
		signature = [bool(config.EMC.record_show_real_length.value), st.st_size, int(st.st_mtime)]
		for sidecar in [path + ext for ext in SIDECARS] + [os.path.splitext(path)[0] + ".eit"]:
			try:
				st = os.stat(sidecar)
				signature += [st.st_size, int(st.st_mtime)]
			except OSError:
				signature += [-1, -1]
		return signature

	def lookup(self, path):
		if self.entries is None:
			self.__load()
		signature = self.__signature(path)
		entry = self.entries.get(path)
		try:
			if signature and entry and entry["signature"] == signature:
				return signature, dict(entry["values"])
		except (KeyError, TypeError, ValueError):
			pass
		return signature, {}

	def store(self, path, signature, values):
		if signature:
			self.entries[path] = {"signature": signature, "values": values}
			self.dirty = True

	def getServiceInfo(self, service, path, ext, realInfo):
		if ext == ".ts":
			return CachedServiceInfo(self, service, path, realInfo)
		return realInfo(service)

	def finish(self, currentPath, filelist):
		"""Drop entries of deleted recordings and write the cache if it changed."""
		if self.entries is None:
			return
		present = {path for path, filename, ext in filelist}
		if currentPath and present:
			for path in [p for p in self.entries if os.path.dirname(p) == currentPath.rstrip("/") and p not in present]:
				del self.entries[path]
				self.dirty = True
		if not self.dirty:
			return
		tmp = CACHE_FILE + ".tmp"
		try:
			with open(tmp, "w", encoding="utf-8") as fd:
				json.dump({"version": CACHE_VERSION, "entries": self.entries}, fd)
				fd.flush()
				os.fsync(fd.fileno())
			os.replace(tmp, CACHE_FILE)
			self.dirty = False
		except Exception as ex:
			emcDebugOut(f"[EMCMetaCache] save: {ex}")


metaCache = EMCMetaCache()
