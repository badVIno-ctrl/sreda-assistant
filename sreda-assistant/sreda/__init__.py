# Bootstrapper for zipped core modules with disk fallback
import os
import sys
import zipfile
import importlib.abc
import importlib.machinery

class ZipDiskPathFinder(importlib.abc.MetaPathFinder):
    def __init__(self, zip_path, disk_root):
        self.zip_path = zip_path
        self.disk_root = disk_root
        self.zip_file = zipfile.ZipFile(zip_path, 'r')
        
    def find_spec(self, fullname, path, target=None):
        if not fullname.startswith("core."):
            return None
            
        rel_path = fullname.replace(".", "/") + ".py"
        disk_path = os.path.join(self.disk_root, rel_path)
        if os.path.exists(disk_path):
            return None
            
        dir_init_path = os.path.join(self.disk_root, fullname.replace(".", "/"), "__init__.py")
        if os.path.exists(dir_init_path):
            return None
            
        try:
            self.zip_file.getinfo(rel_path)
        except KeyError:
            # Try subpackage init
            dir_path = rel_path[:-3] + "/__init__.py"
            try:
                self.zip_file.getinfo(dir_path)
                rel_path = dir_path
            except KeyError:
                return None
                
        loader = ZipDiskPathLoader(self.zip_file, rel_path, os.path.join(self.disk_root, rel_path))
        is_package = rel_path.endswith("__init__.py")
        spec = importlib.machinery.ModuleSpec(fullname, loader, origin=os.path.join(self.disk_root, rel_path), is_package=is_package)
        return spec

class ZipDiskPathLoader(importlib.abc.Loader):
    def __init__(self, zip_file, zip_rel_path, disk_path):
        self.zip_file = zip_file
        self.zip_rel_path = zip_rel_path
        self.disk_path = disk_path
        
    def create_module(self, spec):
        return None
        
    def exec_module(self, module):
        code_bytes = self.zip_file.read(self.zip_rel_path)
        code = compile(code_bytes, self.disk_path, 'exec')
        module.__file__ = self.disk_path
        exec(code, module.__dict__)

# Locate the zip file in the parent directory of this core/ folder
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
zip_file_path = os.path.join(parent_dir, "core_modules.zip")

if os.path.exists(zip_file_path):
    sys.meta_path.insert(0, ZipDiskPathFinder(zip_file_path, parent_dir))
