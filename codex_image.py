import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

import numpy as np
from PIL import Image


def _codex_executable():
    # macOS desktop apps may not inherit the Homebrew shell PATH.
    candidates = [shutil.which('codex'), '/opt/homebrew/bin/codex', '/usr/local/bin/codex']
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    raise RuntimeError('Install Codex CLI and run codex login with your ChatGPT account.')


def _output_file(events, image_root):
    thread_id = None
    completed = False
    for line in events.splitlines():
        event = json.loads(line)
        if event.get('type') == 'thread.started':
            thread_id = str(UUID(event['thread_id']))
        elif event.get('type') == 'turn.completed':
            completed = True
    if not thread_id or not completed:
        raise RuntimeError('Codex did not complete the image generation turn.')
    folder = image_root / thread_id
    images = [p for p in folder.glob('*.png') if p.is_file() and not p.is_symlink()]
    if folder.is_symlink() or len(images) != 1:
        raise RuntimeError('Expected one generated PNG from this Codex turn. Check image generation availability in Codex CLI.')
    return images[0]


class GPTImgCodexGenerate:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {
            'prompt': ('STRING', {'multiline': True, 'default': 'A faceted blue crystal on white.'}),
            'timeout_sec': ('INT', {'default': 360, 'min': 30, 'max': 3600}),
        }}

    RETURN_TYPES = ('IMAGE',)
    FUNCTION = 'generate'
    CATEGORY = 'GPT img'

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        # Each queued generation requests a fresh image, even for an identical prompt.
        return float('nan')

    def generate(self, prompt, timeout_sec):
        import torch

        if not prompt.strip():
            raise ValueError('Enter an image description.')
        executable = _codex_executable()
        env = os.environ.copy()
        env.pop('OPENAI_API_KEY', None)
        env['PATH'] = os.pathsep.join([str(Path(executable).parent), env.get('PATH', '')])
        command = [executable, 'exec', '--ignore-user-config', '--ephemeral', '--skip-git-repo-check',
                   '--sandbox', 'read-only', '--disable', 'apps', '--disable', 'shell_tool',
                   '--disable', 'unified_exec', '--disable', 'multi_agent', '--disable', 'plugins',
                   '--enable', 'image_generation', '--json', '-']
        request = ('Use only the built-in image generation tool, exactly once. Create one PNG from '
                   'the following visual description. Finish after generating it.\n\n' + prompt)
        with tempfile.TemporaryDirectory(prefix='comfy-codex-') as workspace:
            try:
                result = subprocess.run(command, cwd=workspace, env=env, input=request, text=True,
                                        capture_output=True, timeout=timeout_sec, check=False)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError('Codex image generation timed out. Increase timeout_sec and retry.') from exc
        if result.returncode:
            raise RuntimeError('Codex CLI failed. Check codex login status, your usage limit, and your CLI version.')
        codex_home = Path(env.get('CODEX_HOME') or Path.home() / '.codex')
        path = _output_file(result.stdout, codex_home / 'generated_images')
        with Image.open(path) as image:
            pixels = np.asarray(image.convert('RGB'), dtype=np.float32) / 255.0
        return (torch.from_numpy(pixels).unsqueeze(0),)
