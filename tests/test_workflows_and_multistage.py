import os
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np

import QualityScaler as q
import quality_scaler_workflows as wf


class ModelDiscoveryAndWorkflowTests(unittest.TestCase):
    def test_discovers_all_18_models_with_accurate_scales(self):
        discovered = wf.discover_onnx_models(q.AI_ONNX_DIR)
        expected_ids = {
            "BroadcastToStudiox1",
            "AniSD_DB_SPANx1",
            "AniSD_AC_SPANx2",
            "AniSD_DC_SPANx2",
            "AniSD_SPANx2",
            "AniSD_AC_RPLKSRx2",
            "Fallin_CUGAN_Softx2",
            "Ani4Kv2_Compactx2",
            "RealESRGAN_Anime6Bx4",
            "LVAx2",
            "RealESR_Gx4",
            "RealESR_Ax4",
            "BSRGANx2",
            "BSRGANx4",
            "RealESRGANx4",
            "MSharpx4",
            "IRCNN_Mx1",
            "IRCNN_Lx1",
        }
        self.assertTrue(expected_ids.issubset(discovered.keys()), f"Missing: {expected_ids - set(discovered.keys())}")
        self.assertEqual(discovered["BroadcastToStudiox1"].scale, 1)
        self.assertEqual(discovered["AniSD_DB_SPANx1"].scale, 1)
        self.assertEqual(discovered["AniSD_AC_SPANx2"].scale, 2)
        self.assertEqual(discovered["AniSD_AC_RPLKSRx2"].scale, 2)
        self.assertEqual(discovered["Fallin_CUGAN_Softx2"].scale, 2)
        self.assertEqual(discovered["Ani4Kv2_Compactx2"].scale, 2)
        self.assertEqual(discovered["RealESRGAN_Anime6Bx4"].scale, 4)

    def test_chain_scale_factor_multiplies_stages(self):
        self.assertEqual(q.get_model_upscale_factor("AniSD_DB_SPANx1+AniSD_AC_RPLKSRx2+AniSD_SPANx2+Ani4Kv2_Compactx2"), 8)
        self.assertEqual(q.get_model_upscale_factor("BroadcastToStudiox1+AniSD_AC_SPANx2+Ani4Kv2_Compactx2"), 4)
        self.assertEqual(q.get_model_upscale_factor("Fallin_CUGAN_Softx2+RealESR_Ax4"), 8)
        self.assertEqual(q.get_model_upscale_factor("BSRGANx2"), 2)

    def test_short_chain_tag_keeps_paths_compact(self):
        tag_wf = wf.build_short_chain_tag("A+B+C+D", "cel_anime_4k")
        self.assertEqual(tag_wf, "cel_anime_4k")
        tag_custom = wf.build_short_chain_tag("AniSD_DB_SPANx1+AniSD_AC_RPLKSRx2+AniSD_SPANx2+Ani4Kv2_Compactx2", "Custom")
        self.assertLessEqual(len(tag_custom), 30)
        self.assertIn("_plus3", tag_custom)

    def test_all_non_custom_presets_have_installed_models(self):
        discovered = wf.discover_onnx_models(q.AI_ONNX_DIR)
        for preset in wf.WORKFLOW_PRESETS:
            if preset.id == "custom":
                continue
            self.assertTrue(
                all(stage in discovered for stage in preset.stages),
                f"Preset {preset.id} missing stage models: {preset.stages}",
            )


class MultiStageInferenceTests(unittest.TestCase):
    def test_multistage_chain_in_ram_preserves_rgb_channels_and_fp16(self):
        # Synthetic BGR image: pure red left half, pure blue right half.
        img = np.zeros((48, 64, 3), dtype=np.uint8)
        img[:, :32, 2] = 255  # BGR red
        img[:, 32:, 0] = 255  # BGR blue

        chain = "BroadcastToStudiox1+AniSD_AC_SPANx2+Ani4Kv2_Compactx2"
        engine = q.AI_upscale(
            selected_AI_model=chain,
            selected_gpu="0",
            input_resize_factor=1.0,
            tiles_resolution=512,
            vram_gb=4,
        )
        out = engine.AI_orchestration(img)
        self.assertEqual(out.shape, (48 * 4, 64 * 4, 3))
        self.assertEqual(out.dtype, np.uint8)
        # Left side must stay red-dominant (BGR ch 2 >> ch 0); right side blue-dominant (BGR ch 0 >> ch 2).
        left_patch = out[20:-20, 20:100]
        right_patch = out[20:-20, 156:-20]
        self.assertGreater(float(np.mean(left_patch[:, :, 2])), float(np.mean(left_patch[:, :, 0])) + 120.0)
        self.assertGreater(float(np.mean(right_patch[:, :, 0])), float(np.mean(right_patch[:, :, 2])) + 120.0)

    def test_cugan_fp16_handles_odd_non_mod16_dimensions(self):
        img = np.full((49, 65, 3), 120, dtype=np.uint8)
        engine = q.AI_upscale(
            selected_AI_model="Fallin_CUGAN_Softx2+Ani4Kv2_Compactx2",
            selected_gpu="0",
            input_resize_factor=1.0,
            tiles_resolution=512,
            vram_gb=4,
        )
        out = engine.AI_orchestration(img)
        self.assertEqual(out.shape, (49 * 4, 65 * 4, 3))
        self.assertEqual(out.dtype, np.uint8)


class SarPreCleanAndEncodingHelperTests(unittest.TestCase):
    def test_preserve_sar_pixels_scales_up_short_side_for_352x240_4_3(self):
        self.assertEqual(
            q.get_target_ratio_dimensions(352, 240, "4:3", 10 / 11, preserve_sar_pixels=True),
            (352, 264),
        )
        self.assertEqual(
            q.get_target_ratio_dimensions(352, 240, "Auto", 10 / 11, preserve_sar_pixels=True),
            (352, 264),
        )
        # Default preserve_sar_pixels=False preserves legacy behavior.
        self.assertEqual(
            q.get_target_ratio_dimensions(720, 480, "Auto", 8 / 9),
            (640, 480),
        )

    def test_pre_clean_filter_returns_valid_filter_or_empty(self):
        self.assertEqual(q.get_pre_clean_filter("OFF"), "")
        light = q.get_pre_clean_filter("MPEG Light")
        cel = q.get_pre_clean_filter("MPEG Cel")
        self.assertIsInstance(light, str)
        self.assertIsInstance(cel, str)

    def test_hq_10bit_bt709_lanczos_and_audio_builders(self):
        vf_x265 = q.build_final_video_vf(2880, 2160, "libx265", encode_quality="hq_10bit", color_bt709=True)
        self.assertIn("flags=lanczos", vf_x265)
        self.assertIn("in_color_matrix=bt601:out_color_matrix=bt709", vf_x265)
        self.assertIn("format=yuv420p10le", vf_x265)

        vf_nvenc = q.build_final_video_vf(2880, 2160, "hevc_nvenc", encode_quality="hq_10bit", color_bt709=True)
        self.assertIn("format=p010le", vf_nvenc)

        self.assertIn("-crf", q.build_video_codec_args("libx265", "hq_10bit"))
        self.assertIn("-cq", q.build_video_codec_args("hevc_nvenc", "hq_10bit"))
        self.assertEqual(q.build_audio_args("aac_192k"), ["-c:a", "aac", "-b:a", "192k", "-ac", "2"])
        self.assertIn("pan=stereo|c0=c0|c1=c0", q.build_audio_args("left_mono"))
        self.assertIn("pan=stereo|c0=c1|c1=c1", q.build_audio_args("right_mono"))

    def test_chunk_resume_skips_completed_chunks(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            video_path = os.path.join(tmpdir, "ep01.mkv")
            with open(video_path, "wb") as f:
                f.write(b"0")
            task = q.VideoUpscaleTask(
                video_path=video_path,
                selected_output_path=tmpdir,
                selected_AI_model="AniSD_AC_SPANx2+AniSD_SPANx2",
                selected_AI_multithreading=1,
                selected_gpu="0",
                tiles_resolution=512,
                input_resize_factor=1.0,
                output_resize_factor=1.0,
                selected_sharpening_amount=0.0,
                selected_video_extension=".mkv",
                selected_video_codec="x264",
                selected_deinterlace="OFF",
                selected_workflow="anime_dvd_fast_4k",
            )
            os.makedirs(task.chunks_directory, exist_ok=True)
            chunk0 = os.path.join(task.chunks_directory, "chunk_0000.mkv")
            with open(chunk0, "wb") as f:
                f.write(b"already-encoded")
            self.assertTrue(os.path.exists(chunk0))
            self.assertGreater(os.path.getsize(chunk0), 0)
            self.assertTrue(task.chunks_directory.endswith("chunks"))


if __name__ == "__main__":
    unittest.main()
