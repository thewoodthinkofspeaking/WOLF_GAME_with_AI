import os
import unittest

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from whale_pet.services.cuda_distance import CudaDistance, CudaError
from whale_pet.services.fast_track import PRESETS, Reaction
from whale_pet.ui.pet_window import SpriteStore
from whale_pet.ui.reaction_stage import FastTrack


class DeferredJobs:
    def __init__(self):
        self.jobs = []

    def start(self, job):
        self.jobs.append(job)


class FastTrackRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_repeated_sprite_draws_reuse_the_scaled_pixmap(self):
        sprites = SpriteStore()
        first = sprites.scaled("idle", "deepseek", 260, 260)
        self.assertFalse(first.isNull())
        sprites.scaled("happy", "deepseek", 260, 260)
        self.assertEqual(first.cacheKey(), sprites.scaled("idle", "deepseek", 260, 260).cacheKey())
        self.assertNotEqual(first.cacheKey(), sprites.scaled("idle", "deepseek", 320, 320).cacheKey())

    def test_latest_preset_replaces_pending_presets_without_emitting_retired_result(self):
        track = FastTrack()
        pool = track.pool = DeferredJobs()
        computed = []
        emitted = []

        def sample(_audio, _level, _frame, _face, preset):
            computed.append(preset)
            return Reaction(preset, "idle", (), 0.0), 0.0, None

        track.processor.sample = sample
        track.reaction.connect(lambda result: emitted.append(result.index))
        track.sample(0)
        track.sample(1)
        track.sample(5)
        self.assertEqual(len(pool.jobs), 1)
        pool.jobs[0].run()
        self.app.processEvents()
        self.assertEqual(emitted, [])
        self.assertEqual(len(pool.jobs), 2)
        pool.jobs[1].run()
        self.app.processEvents()
        self.assertEqual(computed, [0, 5])
        self.assertEqual(emitted, [5])

    @unittest.skipUnless(os.name == "nt", "Windows CUDA driver")
    def test_cuda_distances_match_the_masked_reference(self):
        prototypes = np.asarray(PRESETS, dtype=np.float32)
        try:
            cuda = CudaDistance(prototypes)
        except (CudaError, OSError) as exc:
            self.skipTest(str(exc))
        try:
            for mask in ((1, 1, 1, 1, 1), (0, 1, 0, 1, 0), (0, 0, 0, 0, 0)):
                feature = prototypes[3]
                expected = np.sum((prototypes - feature) ** 2 * mask, axis=1)
                np.testing.assert_allclose(cuda.compute(feature, mask), expected, atol=1e-6)
        finally:
            cuda.close()
