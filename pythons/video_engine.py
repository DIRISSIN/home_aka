"""
FFmpeg Media Compiler facade.

MoviePy is not part of this pipeline. Import compile_video / VideoAST.
"""

from media_compiler.ast import CompileResult, VideoAST
from media_compiler.pipeline import compile_video

__all__ = ["CompileResult", "VideoAST", "compile_video"]
