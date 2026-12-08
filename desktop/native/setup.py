"""Compile the desktop drawing engine with the target platform's C++ compiler."""
from pathlib import Path

from pybind11.setup_helpers import Pybind11Extension, build_ext
from setuptools import setup

source = Path(__file__).resolve().with_name("engine.cpp")
setup(
    name="fixboi-native-engine",
    version="1.0",
    ext_modules=[Pybind11Extension("_drawing_engine", [str(source)], cxx_std=17)],
    cmdclass={"build_ext": build_ext},
)
