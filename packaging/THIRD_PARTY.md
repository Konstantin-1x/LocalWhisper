# Third-party software

LocalWhisper's original code is covered by the MIT license in LICENSE. Third-party components retain their own terms. See _internal/notices/INDEX.txt for the locked build environment, including tools that are not shipped. Python.txt covers CPython. NVML.txt contains the NVIDIA Python binding's BSD notice.

The CTranslate2 and tokenizers wheels omit their license texts. The included copies come from [CTranslate2 v4.9.4](https://github.com/OpenNMT/CTranslate2/blob/v4.9.4/LICENSE) and [tokenizers v0.23.3](https://github.com/huggingface/tokenizers/blob/v0.23.3/LICENSE). The sherpa-onnx-core native runtime and sherpa_onnx bindings are from the same [Apache-2.0 project](https://github.com/k2-fsa/sherpa-onnx/tree/v2.0.4). See the sherpa_onnx entry for its license.

Qt 6.12.1, Qt for Python / PySide6 6.12.1 and Shiboken are used as dynamically linked, replaceable libraries under the GNU LGPL v3. The GPL v3 text is included by reference in the LGPL. Users may replace the libraries with compatible modified versions and reverse-engineer the application to debug changes to those libraries. Keep the original directory layout and ABI. No changes were made to the Qt library source. Corresponding source and build files are available from https://download.qt.io/archive/qt/6.12/6.12.1/submodules/ and https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.1 . For assistance obtaining corresponding library source for this release, please open an issue at https://github.com/Konstantin-1x/LocalWhisper/issues .

Audio/video support uses separate dynamically linked FFmpeg builds from Qt Multimedia and PyAV. The Qt avcodec DLL reports LGPL 2.1 or later. The PyAV 19.1.0 avcodec DLL reports LGPL 3 or later and imports x264 and x265 DLLs. Its license string alone does not establish redistribution rights for those libraries. See [FFmpeg](https://ffmpeg.org/download.html), [PyAV build sources](https://github.com/PyAV-Org/pyav-ffmpeg) and the [upstream licensing discussion](https://github.com/PyAV-Org/PyAV/issues/2270). The FFmpeg libraries may be exchanged independently with compatible builds.

NVIDIA CUDA and cuDNN redistributable runtime components remain subject to NVIDIA's terms. The NVIDIA driver is not included. See https://docs.nvidia.com/cuda/eula/ and https://docs.nvidia.com/deeplearning/cudnn/backend/latest/reference/eula.html .

Model weights are not included. Their upstream terms apply separately.
