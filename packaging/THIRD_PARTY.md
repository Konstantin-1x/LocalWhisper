# Third-party software

The LocalWhisper application itself has no project license. The following notices apply to third-party components only. Consult the package-specific notices in _internal/notices as well.

Qt 6.12.1, Qt for Python / PySide6 6.12.1 and Shiboken are used as dynamically linked, replaceable libraries under the GNU LGPL v3. The GPL v3 text is included by reference in the LGPL. Users may replace the libraries with compatible modified versions and reverse-engineer the application to debug changes to those libraries. Keep the original directory layout and ABI. No changes were made to the Qt library source. Corresponding source and build files are available from https://download.qt.io/archive/qt/6.12/6.12.1/submodules/ and https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.1 . For assistance obtaining corresponding library source for this release, please open an issue at https://github.com/Konstantin-1x/LocalWhisper/issues .

Audio/video support uses PyAV and dynamically linked FFmpeg. The applicable license depends on the FFmpeg build and codecs. FFmpeg library source and build information are available from https://ffmpeg.org/download.html and https://github.com/PyAV-Org/pyav-ffmpeg . The FFmpeg libraries may be exchanged independently with compatible builds.

NVIDIA CUDA and cuDNN redistributable runtime components remain subject to NVIDIA's terms. The NVIDIA driver is not included. See https://docs.nvidia.com/cuda/eula/ and https://docs.nvidia.com/deeplearning/cudnn/backend/latest/reference/eula.html .

Model weights are not included. Their upstream terms apply separately.
