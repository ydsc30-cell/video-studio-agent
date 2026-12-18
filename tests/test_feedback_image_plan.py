"""三案后的修改授权，以及图片计划的实际多图、文字和声音执行。"""
import copy
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import test_reference_analysis as reference_fixture
from common import load_json, save_json, source_record, version_paths, ffmpeg_path, ffprobe_path, file_fingerprint
from preproduction import propose, confirm, mark_presented, apply_feedback, check_confirmation, check_execution, digest, build_execution_plan
from image_plan import render_image_plan
from plan_alignment import init as init_alignment, check as check_alignment, render_md as render_alignment_md
from content_fixtures import enrich, add_publish, image_motion_contract, silent_audio_contract
from content_design import transfer_content


class FeedbackImageTests(unittest.TestCase):
    def setUp(self):
        self.f=reference_fixture.ReferenceTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.job=self.f.job

    def test_feedback_updates_and_executes_without_second_confirmation(self):
        proposal=propose(self.job);mark_presented(self.job)
        self.f.draft["plans"][0]["viewer_plan"]["publish_title"]="修改后的标题"
        add_publish(self.f.draft["plans"][0], self.f.record["asset_id"])
        self.f.save("plan_drafts",self.f.draft)
        result=apply_feedback(self.job,proposal["revision"],"A","A发布标题改成修改后的标题","更换发布标题")
        self.assertEqual(result["mode"],"user_revision")
        self.assertEqual(check_confirmation(self.job)["selected_plan"]["viewer_plan"]["publish_title"],"修改后的标题")
        # 连续修改无需每轮重展示；仍保留逐轮归档。
        self.f.draft["plans"][0]["viewer_plan"]["publish_title"]="再次修改"
        add_publish(self.f.draft["plans"][0], self.f.record["asset_id"])
        self.f.save("plan_drafts",self.f.draft)
        next_result=apply_feedback(self.job,result["revision"],"A","再改成再次修改","第二次标题修改")
        self.assertNotEqual(next_result["revision"],result["revision"])
        self.assertTrue((self.job/"work/preproduction"/result["revision"]/"approval.json").exists())

    def test_user_requests_plan_again_keeps_waiting(self):
        proposal=propose(self.job);mark_presented(self.job)
        result=apply_feedback(self.job,proposal["revision"],"A","改短一点，先再给我看看方案","重新展示",show_again=True)
        self.assertNotIn("selected_plan",result)
        with self.assertRaises(ValueError):check_confirmation(self.job)

    def test_cannot_treat_unshown_initial_idea_as_revision(self):
        proposal=propose(self.job)
        with self.assertRaisesRegex(ValueError,"尚未完整展示"):
            apply_feedback(self.job,proposal["revision"],"A","改短一点","修改时长")

    def test_stale_feedback_revision_rejected(self):
        proposal=propose(self.job);mark_presented(self.job)
        apply_feedback(self.job,proposal["revision"],"A","改A","更新A")
        with self.assertRaisesRegex(ValueError,"过期版本"):
            apply_feedback(self.job,proposal["revision"],"A","再改A","更新A")

    def image_fixture(self):
        # 三张纯色图片，配相同时间轴：可通过输出像素检验顺序和文字出现时间。
        self.f.fixture.source.unlink()
        records=[]
        for index,color in enumerate(["blue","red","green"]):
            source=self.job/"input"/f"image-{index}.png"
            Image.new("RGB",(320,180),color).save(source)
            records.append(source_record(source,self.job))
        self.f.record=records[0]
        self.f.save("sources",{"schema_version":1,"job_id":self.job.name,"sources":records})
        material={"schema_version":1,"job_id":self.job.name,"sources":[{"asset_id":r["asset_id"],"media_type":"image","observations":[{"modality":"visual","description":"合成纯色图","evidence":"本测试生成"}],"limitations":[]} for r in records],"overall_facts":["三张合成图"],"unknowns":[]}
        self.f.save("material_understanding",material)
        director=load_json(self.job/"work/director_brief.json");director["material_understanding_digest"]=digest(material);self.f.save("director_brief",director)
        brief=load_json(self.job/"brief.json");brief["output_spec"]={"width":320,"height":180,"aspect_ratio":"16:9"};save_json(self.job/"brief.json",brief)
        rows=[(0,3),(3,8),(8,12)]
        for candidate in self.f.draft["plans"]:
            candidate["output_spec"]=brief["output_spec"]
            candidate["shots"]=[{"asset_id":r["asset_id"],"observation":"纯色测试图","usage":"检查逐段执行"} for r in records]
            view=candidate["viewer_plan"]
            view.update(video_title="不添加",video_subtitle="不添加",cover_title="COVER",cover_subtitle="")
            view["cover_subtitle"]="不添加"
            for i,row in enumerate(view["timeline"]):
                row["source_asset_ids"]=[records[i]["asset_id"]]
                row["text_elements"]=[]
            view["timeline"][0]["text_elements"]=[{"type":"creative_copy","text":"CHECK","start":1,"end":2,"position":"center","source":"director","reason":"检查精确时段"}]
            enrich(candidate, records[0]["asset_id"])
            candidate["execution_mode"]="image_motion"
            candidate["audio_contract"]=silent_audio_contract()
            candidate["audio"].update(bgm=False,preserve_original=False,note="三张静态测试图保持完全静音",sfx="不添加")
            candidate["image_motion_contract"]=image_motion_contract(view["timeline"],records[0]["asset_id"])
            for segment,record in zip(candidate["image_motion_contract"],records):
                segment["asset_id"]=record["asset_id"]
        self.f.bind();proposal=propose(self.job);mark_presented(self.job);approval=confirm(self.job,"A","测试夹具选择A")
        view=approval["selected_plan"]["viewer_plan"]
        motion={"zoom_start":1,"zoom_end":1.1,"x_start":0.5,"x_end":0.5,"y_start":0.5,"y_end":0.5}
        plan={"schema_version":1,"job_id":self.job.name,"version":"v001","title":"image-test","source_asset_ids":[r["asset_id"] for r in records],"creative_origin":"original","reference_policy":"analysis_only","format":"image_motion","duration_sec":12,"cover_time":0.5,"audio":{"policy":"optional","preserve_original":True,"path":None},"visual":{"mode":"none"},"selected_candidate_id":"A","proposal_revision":approval["revision"],"approved_viewer_plan":view,"text_source":"approved_viewer_plan","cover":{"title":"COVER","subtitle":""},"publish":{"title":view["publish_title"],"description":"测试"},"edge_fades":{"in":0,"out":0},"image_segments":[{"asset_id":r["asset_id"],"start":start,"end":end,"motion":copy.deepcopy(motion)} for r,(start,end) in zip(records,rows)]}
        plan=transfer_content(approval["selected_plan"],plan)
        paths=version_paths(self.job,"v001");save_json(paths["work"]/"plan.json",plan)
        return plan,paths

    def test_image_segments_must_match_viewer_plan(self):
        plan,paths=self.image_fixture();check_execution(self.job,"v001")
        for change in [lambda p:p["image_segments"][1].update(start=4),lambda p:p["image_segments"][0].update(asset_id=p["source_asset_ids"][1]),lambda p:p["image_segments"][0]["motion"].update(zoom_end=99)]:
            altered=copy.deepcopy(plan);change(altered);save_json(paths["work"]/"plan.json",altered)
            with self.assertRaises(ValueError):check_execution(self.job,"v001")

    def test_cli_overrides_do_not_replace_plan(self):
        import image_to_video
        self.image_fixture()
        with patch.object(sys,"argv",["image_to_video.py","--job",str(self.job),"--version","v001","--title","错误标题"]):
            with self.assertRaisesRegex(SystemExit,"CLI不能覆盖"):
                image_to_video.main()

    def frame(self,video,time):
        result=subprocess.run([ffmpeg_path(),"-v","error","-ss",str(time),"-i",str(video),"-frames:v","1","-f","image2pipe","-vcodec","png","-"],check=True,capture_output=True)
        return Image.open(io.BytesIO(result.stdout)).convert("RGB")

    def test_real_multiphoto_render_exact_text_and_silent_audio(self):
        plan,paths=self.image_fixture()
        paths["output"].mkdir(parents=True,exist_ok=True)
        (paths["output"]/"preview.mp4").write_bytes(b"preview")
        (paths["output"]/"preview_cover.png").write_bytes(b"preview-cover")
        output=render_image_plan(self.job,"v001")
        before,inside,after=[self.frame(output,time) for time in [0.5,1.5,2.5]]
        white=lambda im:sum(r>180 and g>180 and b>180 for r,g,b in im.get_flattened_data())
        self.assertEqual(white(before),0);self.assertGreater(white(inside),100);self.assertEqual(white(after),0)
        for time,channel in [(0.5,2),(4,0),(9,1)]:
            pixel=self.frame(output,time).getpixel((160,90));self.assertEqual(pixel.index(max(pixel)),channel)
        import json
        metadata=json.loads(subprocess.run([ffprobe_path(),"-v","error","-show_streams","-show_format","-of","json",str(output)],capture_output=True,text=True,check=True).stdout)
        self.assertAlmostEqual(float(metadata["format"]["duration"]),12,delta=0.05)
        self.assertFalse(any(s["codec_type"]=="audio" for s in metadata["streams"]))
        self.assertGreater(white(Image.open(paths["output"]/"cover.png").convert("RGB")),0)
        self.assertFalse((paths["output"]/"preview.mp4").exists())
        self.assertFalse((paths["output"]/"preview_cover.png").exists())
        paths["qa"].mkdir(parents=True, exist_ok=True)
        evidence = paths["qa"] / "image-motion-review.png"
        self.frame(output, 4).save(evidence)
        alignment = init_alignment(self.job, "v001")
        alignment["review"].update(
            full_playback_completed=True,
            audio_reviewed=False,
            review_method="完整播放成片并逐段核对图片、文字、静音和衔接",
        )
        relative = evidence.relative_to(self.job).as_posix()
        for item in alignment["checks"]:
            item["actual"] = {
                "render_parameters_verified": True,
                "output_start": item["expected"]["start"],
                "output_end": item["expected"]["end"],
            }
            for field in ("picture_result", "text_result", "audio_result", "transition_result"):
                item[field] = "passed"
            item["evidence"] = [relative]
            item["finding"] = "实际图片段、文字时段、静音和段落衔接均与确认合同一致"
        save_json(paths["qa"] / "plan_alignment.json", alignment)
        check_alignment(self.job, "v001")
        render_alignment_md(self.job, "v001")
        original_command = (paths["work"] / "render_command.txt").read_text(encoding="utf-8")
        (paths["work"] / "render_command.txt").write_text(original_command + " stale", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "render_command_digest"):
            check_alignment(self.job, "v001")
        (paths["work"] / "render_command.txt").write_text(original_command, encoding="utf-8")
        check_alignment(self.job, "v001", require_markdown=True)

    def test_image_preview_uses_revised_plan_bgm_and_sfx(self):
        import json
        plan,paths=self.image_fixture()
        test_library=self.job/"test-library"
        tone=test_library/"bgm/tracks/tone.wav";tone.parent.mkdir(parents=True)
        pop=test_library/"sfx/pop.wav";pop.parent.mkdir(parents=True)
        subprocess.run([ffmpeg_path(),"-y","-v","error","-f","lavfi","-i","sine=frequency=440:sample_rate=44100","-t","2",str(tone)],capture_output=True,check=True)
        subprocess.run([ffmpeg_path(),"-y","-v","error","-f","lavfi","-i","sine=frequency=880:sample_rate=44100","-t","0.2",str(pop)],capture_output=True,check=True)
        brief=load_json(self.job/"brief.json");brief["bgm_requested"]=True;save_json(self.job/"brief.json",brief)
        for candidate in self.f.draft["plans"]:
            candidate["audio"].update(bgm=True,bgm_style="合成测试音",bgm_status="已选定",sfx="1秒提示音",note="使用BGM和1秒提示音，不保留原声")
            candidate["audio_contract"]["bgm"].update(
                enabled=True,asset=str(tone),fingerprint=file_fingerprint(tone),style="合成测试音",volume=0.1,
            )
            candidate["audio_contract"]["sfx"]=[{
                "asset":str(pop),"fingerprint":file_fingerprint(pop),"at":1,"volume":0.1,
                "fade_in":0,"fade_out":0,"narrative_function":"在第一段中提示信息出现",
            }]
        self.f.bind()
        approval=apply_feedback(self.job,plan["proposal_revision"],"A","加上测试音乐和1秒提示音","更新声音")
        plan=build_execution_plan(self.job,"v001")
        paths["output"].mkdir(parents=True,exist_ok=True)
        (paths["output"]/"publish.txt").write_text("旧文案",encoding="utf-8")
        with patch("contracts.LIBRARY_DIR",test_library),patch("bgm_fetch.validate_plan_bgm"):
            output=render_image_plan(self.job,"v001",preview=True)
        self.assertEqual(output,paths["output"]/"preview.mp4")
        self.assertEqual(list(paths["output"].glob("*.mp4")),[paths["output"]/"preview.mp4"])
        self.assertTrue((paths["output"]/"preview_cover.png").is_file())
        publish=(paths["output"]/"publish.txt").read_text(encoding="utf-8")
        self.assertIn(plan["publish"]["title"],publish)
        self.assertNotIn("旧文案",publish)
        metadata=json.loads(subprocess.run([ffprobe_path(),"-v","error","-show_streams","-of","json",str(output)],capture_output=True,text=True,check=True).stdout)
        self.assertTrue(any(s["codec_type"]=="audio" for s in metadata["streams"]))
        audio=subprocess.run([ffmpeg_path(),"-v","info","-i",str(output),"-vn","-af","volumedetect","-f","null","-"],capture_output=True,text=True,check=True).stderr
        self.assertIn("mean_volume:",audio);self.assertNotIn("mean_volume: -inf",audio)

    def test_unconfirmed_image_plan_cannot_render(self):
        _,paths=self.image_fixture()
        (self.job/"work/approval.json").unlink()
        with self.assertRaisesRegex(ValueError,"尚未确认"):
            render_image_plan(self.job,"v001")
        self.assertFalse(paths["output"].exists())

if __name__=="__main__":unittest.main()
