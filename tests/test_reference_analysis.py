"""参考学习闭环，夹具在临时目录，不读取用户任务。"""
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import test_preproduction as preproduction_fixture
from common import load_json, save_json, file_fingerprint, job_input_files, load_config
from preproduction import current_inputs, propose, confirm, check_confirmation, digest
from reference_analysis import check_references, check_mapping, import_references, check_benchmark
from make_subtitles import approved_cues, build_ass, collect_words
from content_fixtures import enrich, video_shots, silent_audio_contract
from content_design import transfer_content
from plan_alignment import init as init_alignment, render_md as render_alignment_md


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        # 复用前置流程夹具数据，不继承其测试。
        self.fixture = preproduction_fixture.PreproductionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.job, self.record = self.fixture.job, self.fixture.record
        self.draft = copy.deepcopy(self.fixture.draft)
        for plan in self.draft["plans"]:
            plan["reference_application"] = {"mapping_ids": [], "explanation": "没有合适参考，按素材重新构思"}
        self.bind()

    def save(self, name, data):
        save_json(self.job / "work" / (name + ".json"), data)

    def bind(self, mappings=None):
        inputs = current_inputs(self.job)
        material = load_json(self.job / "work/material_understanding.json")
        refs = check_references(self.job, inputs["brief"])
        mapping = {"schema_version": 1, "job_id": self.job.name,
                   "inputs_digest": digest({"brief": inputs["brief"], "sources": inputs["sources"], "material": material, "references": refs}),
                   "mappings": mappings or [], "summary": "根据可用证据匹配"}
        self.save("creative_mapping", mapping)
        director = load_json(self.job / "work/director_brief.json")
        director["creative_mapping_digest"] = digest(mapping)
        self.save("director_brief", director)
        self.save("plan_drafts", self.draft)

    def with_reference(self):
        source = self.job / "fixture-reference.mp4"
        source.write_bytes(b"reference-video")
        with patch("reference_analysis.probe", return_value={}), patch("reference_analysis.summarize", return_value={"type":"video", "duration_sec":10, "has_audio":False}):
            registry = import_references(self.job, [source], "user", "学习结果呈现")
        rid = registry["sources"][0]["reference_id"]
        facts = {"schema_version":1,"job_id":self.job.name,"reference_sources_digest":digest(registry),
                 "references":[{"reference_id":rid,"coverage":"partial","observations":[{"evidence_id":"e1","shot_id":"s1","start":0,"end":1,
                 "modality":"visual","description":"显示最终结果","evidence":"夹具测试，不代表真实观看","precision_note":"一秒范围"}],"unknowns":["仅测试证据契约"]}]}
        self.save("reference_understanding",facts)
        patterns = {"schema_version":1,"job_id":self.job.name,"reference_understanding_digest":digest(facts),"patterns":[{
            "pattern_id":"p1","mechanism":"结果前置可能降低理解成本","evidence_ids":["e1"],"function_tags":["hook"],
            "driver_role":"hypothesized_driver","counterfactual":"延后结果可能增加理解成本","alternative_explanations":["账号影响未知"],
            "preconditions":["有清晰结果"],"failure_conditions":["结果难以辨认"],"confidence":"low","evidence_scope":"单片局部",
            "transfer_rule":"先检查原素材是否有可读结果"}],"cross_reference_findings":[],"limitations":["不能证明传播因果"]}
        self.save("reference_patterns",patterns)
        mappings=[{"mapping_id":"m1","pattern_id":"p1","decision":"adapt","source_evidence":[{"asset_id":self.record["asset_id"],"observation_index":0}],
                   "adaptation":"静态图强调已存在细节","constraints":["无连续动作"],"executable":True,"tool_support":"图片推近",
                   "acceptance_check":"结果主体可辨认","reason":"原图具有可见结果"}]
        self.draft["plans"][0]["reference_application"]={"mapping_ids":["m1"],"explanation":"用原图细节承担结果展示"}
        self.bind(mappings)
        return registry, facts, patterns, mappings

    def test_no_reference_creation_and_confirmation(self):
        propose(self.job); confirm(self.job,"A","选A开始")
        self.assertEqual(check_confirmation(self.job)["selected_id"],"A")

    def test_reference_is_not_original_and_cannot_be_used_as_source(self):
        reg, _, _, mappings = self.with_reference()
        self.assertEqual(len(job_input_files(self.job)),1)
        mappings[0]["source_evidence"][0]["asset_id"]=reg["sources"][0]["reference_id"]
        self.bind(mappings)
        with self.assertRaisesRegex(ValueError,"参考片或任务外"):
            propose(self.job)

    def test_reference_chain_proposes_and_invalidates_on_each_change(self):
        self.with_reference();propose(self.job);confirm(self.job,"A","选A开始")
        self.assertEqual(check_confirmation(self.job)["selected_id"],"A")
        for name, key in [("reference_sources","reason"),("reference_patterns","limitations"),("creative_mapping","summary")]:
            original=load_json(self.job / "work" / (name+".json"));changed=copy.deepcopy(original)
            changed[key]=["变化"] if isinstance(changed[key],list) else "变化"
            self.save(name,changed)
            with self.assertRaises(ValueError):check_confirmation(self.job)
            self.save(name,original)
        reg=load_json(self.job / "work/reference_sources.json")
        (self.job/reg["sources"][0]["path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"内容已变化"):check_confirmation(self.job)

    def test_out_of_range_fact_and_missing_evidence_rejected(self):
        _, facts, patterns, _=self.with_reference()
        facts["references"][0]["observations"][0]["end"]=11
        self.save("reference_understanding",facts)
        with self.assertRaisesRegex(ValueError,"时间范围"):check_references(self.job,current_inputs(self.job)["brief"])
        facts["references"][0]["observations"][0]["end"]=1;self.save("reference_understanding",facts)
        patterns["patterns"][0]["evidence_ids"]=["missing"];self.save("reference_patterns",patterns)
        with self.assertRaisesRegex(ValueError,"不存在"):check_references(self.job,current_inputs(self.job)["brief"])

    def test_required_reference_cannot_be_skipped(self):
        brief=load_json(self.job / "brief.json");brief["reference_learning"]["required"]=True;save_json(self.job/"brief.json",brief)
        with self.assertRaisesRegex(ValueError,"不能被静默跳过"):self.bind()

    def test_rejected_or_unexecutable_mapping_cannot_enter_plan(self):
        _,_,_,mappings=self.with_reference()
        mappings[0]["decision"]="reject";mappings[0]["executable"]=False;self.bind(mappings)
        with self.assertRaisesRegex(ValueError,"不可执行"):propose(self.job)

    def test_unknown_is_not_fake_audio(self):
        _,facts,_,_=self.with_reference()
        facts["references"][0]["observations"][0]["modality"]="audio";self.save("reference_understanding",facts)
        with self.assertRaisesRegex(ValueError,"无音轨"):check_references(self.job,current_inputs(self.job)["brief"])

    def test_director_and_mapping_binding_required(self):
        mapping=load_json(self.job/"work/creative_mapping.json");mapping["summary"]="改动";self.save("creative_mapping",mapping)
        with self.assertRaisesRegex(ValueError,"导演判断未绑定"):propose(self.job)

    def test_reference_only_does_not_require_originals(self):
        self.with_reference()
        (self.job/"work/material_understanding.json").unlink()
        self.assertIn("reference_patterns",check_references(self.job,load_json(self.job/"brief.json")))

    def test_benchmark_stale_render_and_gaps_rejected(self):
        self.with_reference();propose(self.job);approval=confirm(self.job,"A","选A开始")
        output=self.job/"output/v001";output.mkdir(parents=True);video=output/"test.mp4";video.write_bytes(b"render1")
        qa=self.job/"work/versions/v001/qa";plan={"duration_sec":12}
        report={"schema_version":1,"job_id":self.job.name,"plan_digest":digest(plan),"approval_digest":digest(approval),
                "output_fingerprint":file_fingerprint(video),"review_method":"测试夹具","checks":[{"mapping_id":"m1","result":"passed","output_start":0,"output_end":1,"evidence":"夹具","finding":"符合测试条件"}],"limitations":[]}
        save_json(qa/"reference_alignment.json",report)
        check_benchmark(self.job,{"output":output,"qa":qa},plan,approval)
        video.write_bytes(b"render2")
        with self.assertRaisesRegex(ValueError,"当前成品"):check_benchmark(self.job,{"output":output,"qa":qa},plan,approval)
        video.write_bytes(b"render1");report["checks"][0]["result"]="gap";save_json(qa/"reference_alignment.json",report)
        with self.assertRaisesRegex(ValueError,"仍有差距"):check_benchmark(self.job,{"output":output,"qa":qa},plan,approval)

    def test_approved_text_uses_exact_timing_and_position(self):
        plan={"approved_viewer_plan":self.draft["plans"][0]["viewer_plan"]}
        cues=approved_cues(plan)
        self.assertEqual([(c["start"],c["end"]) for c in cues],[(0,2.5),(4,7.5)])
        ass=build_ass(cues,load_config())
        self.assertIn("今天的快乐A",ass)
        self.assertIn("pos(540,288)",ass)
        plan["approved_viewer_plan"]["timeline"][0]["text_elements"]=[]
        plan["approved_viewer_plan"]["timeline"][1]["text_elements"]=[]
        self.assertEqual(approved_cues(plan),[])

    def test_real_reference_import_and_text_render(self):
        import subprocess
        import io
        from PIL import Image
        from common import ffmpeg_path
        from render import build_command
        video = self.job / "real-reference.mp4"
        subprocess.run([ffmpeg_path(), "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=30", "-t", "2", "-c:v", "libx264", "-threads", "1", str(video)], check=True, capture_output=True)
        registry = import_references(self.job, [video], "user", "真实媒体导入测试")
        self.assertAlmostEqual(registry["sources"][0]["duration_sec"], 2, delta=0.05)
        self.assertFalse(registry["sources"][0]["has_audio"])
        cfg = load_config(); cfg.update(output_width=320, output_height=180)
        cues = [{"text":"CHECK", "start":0.6, "end":1.2,"position":"center","keywords":[]}]
        ass = self.job / "check.ass"; ass.write_text(build_ass(cues,cfg),encoding="utf-8-sig")
        plan={"segments":[{"source":str(video),"in":0,"out":2}],"audio":{"policy":"optional"},"text_source":"approved_viewer_plan"}
        output=self.job/"text-render.mp4"
        command,_=build_command(plan,cfg,output,ass,False)
        command[-1:-1]=["-threads","1","-filter_complex_threads","1"]
        subprocess.run(command,check=True,capture_output=True)
        counts=[]
        for time in [0.4,0.8,1.4]:
            result=subprocess.run([ffmpeg_path(),"-v","error","-ss",str(time),"-i",str(output),"-frames:v","1","-f","image2pipe","-vcodec","png","-"],check=True,capture_output=True)
            image=Image.open(io.BytesIO(result.stdout)).convert("RGB")
            counts.append(sum(r>180 and g>180 and b>180 for r,g,b in image.get_flattened_data()))
        self.assertGreater(counts[1],100)
        self.assertEqual(counts[0],0);self.assertEqual(counts[2],0)

    def test_v4_render_to_manifest_end_to_end(self):
        import subprocess
        from types import SimpleNamespace
        from common import ffmpeg_path, source_record, version_paths
        from job import cmd_manifest
        import render, make_publish, check_output
        source=self.job/"input/source.mp4"
        subprocess.run([ffmpeg_path(),"-y","-v","error","-f","lavfi","-i","testsrc2=size=320x180:rate=30","-t","12","-c:v","libx264","-threads","1",str(source)],check=True,capture_output=True)
        self.fixture.source.unlink()
        self.record=source_record(source,self.job)
        self.save("sources",{"schema_version":1,"job_id":self.job.name,"sources":[self.record]})
        material={"schema_version":1,"job_id":self.job.name,"sources":[{"asset_id":self.record["asset_id"],"media_type":"video","observations":[{"modality":"visual","description":"合成测试画面","evidence":"FFmpeg生成的测试夹具","source_start":0,"source_end":12}],"limitations":[]}],"overall_facts":["合成夹具"],"unknowns":[]}
        self.save("material_understanding",material)
        director=load_json(self.job/"work/director_brief.json");director["material_understanding_digest"]=digest(material);self.save("director_brief",director)
        brief=load_json(self.job/"brief.json");brief["output_spec"]={"width":320,"height":180,"aspect_ratio":"16:9"};save_json(self.job/"brief.json",brief)
        for candidate in self.draft["plans"]:
            candidate["output_spec"]=brief["output_spec"]
            candidate["shots"]=[{"asset_id":self.record["asset_id"],"observation":"合成测试画面","usage":"测试渲染","source_start":0,"source_end":12}]
            video_shots(candidate, self.record["asset_id"], "合成测试画面")
            candidate["audio_contract"]=silent_audio_contract()
            candidate["audio"].update(preserve_original=False,note="测试源无音轨，成片完全静音")
            enrich(candidate, self.record["asset_id"])
            for row in candidate["viewer_plan"]["timeline"]:row["source_asset_ids"]=[self.record["asset_id"]]
        self.bind()
        from shot_review import generate as generate_shot_review, record as record_shot_review
        review_index = generate_shot_review(self.job)
        for entry in review_index["entries"]:
            record_shot_review(self.job, entry["key"], "起点、中点和终点均与测试时间码对应")
        propose(self.job);approval=confirm(self.job,"A","测试夹具确认，不是用户任务授权")
        view=approval["selected_plan"]["viewer_plan"]
        plan={"schema_version":1,"job_id":self.job.name,"version":"v001","title":"test", "source_asset_ids":[self.record["asset_id"]],"creative_origin":"original","reference_policy":"analysis_only","format":"video_timeline","cover_time":0.5,"edge_fades":approval["selected_plan"]["edge_fades"],"audio":{"policy":"optional","preserve_original":True,"path":None},"visual":{"mode":"none"},"segments":[{"asset_id":self.record["asset_id"],"in":0,"out":12}],"selected_candidate_id":"A","proposal_revision":approval["revision"],"approved_viewer_plan":view,"text_source":"approved_viewer_plan","cover":{"title":view["cover_title"],"subtitle":""},"publish":{"title":view["publish_title"],"description":"自动化测试夹具","hashtags":[]}}
        plan["segments"]=[{"shot_id":shot["shot_id"],"asset_id":shot["asset_id"],"in":shot["source_start"],"out":shot["source_end"],"viewer_segment_index":shot["design"]["timeline_index"]} for shot in approval["selected_plan"]["shots"]]
        plan=transfer_content(approval["selected_plan"],plan)
        paths=version_paths(self.job,"v001");save_json(paths["work"]/"plan.json",plan)
        for module in [render,make_publish,check_output]:
            with patch.object(sys,"argv",[module.__name__,"--job",str(self.job),"--version","v001"]):
                try:
                    module.main()
                except SystemExit as exc:
                    self.assertEqual(exc.code, 0)
        paths["qa"].mkdir(parents=True,exist_ok=True)
        alignment=init_alignment(self.job,"v001")
        alignment["review"].update(full_playback_completed=True,audio_reviewed=False,review_method="完整播放自动化合成夹具并查看复查帧")
        for item in alignment["checks"]:
            item["actual"]={"render_parameters_verified":True,"output_start":item["expected"]["output_start"],"output_end":item["expected"]["output_end"]}
            for field in ("picture_result","text_result","audio_result","transition_result"):item[field]="passed"
            item["finding"]="自动化夹具的画面、文字、静音和转场参数与确认合同一致"
        save_json(paths["qa"]/"plan_alignment.json",alignment)
        render_alignment_md(self.job,"v001")
        video=next(paths["output"].glob("*.mp4"))
        save_json(paths["qa"]/"reference_alignment.json",{"schema_version":1,"job_id":self.job.name,"plan_digest":digest(plan),"approval_digest":digest(approval),"output_fingerprint":file_fingerprint(video),"review_method":"无参考的自动化集成测试","checks":[],"limitations":["非内容质量验证"]})
        cmd_manifest(SimpleNamespace(job=str(self.job),version="v001",plan=None,video=None,cover=None,qa=None))
        manifest=load_json(paths["output"]/"manifest.json")
        review=load_json(paths["qa"]/"review_report.json")
        self.assertEqual(manifest["qa"]["status"],"passed")
        self.assertEqual(review["audio_expectation"],"silent")
        self.assertFalse(review["has_audio"])
        self.assertIn("reference_learning",manifest)
        self.assertEqual(manifest["reference_learning"]["application"]["mapping_ids"],[])

    def test_transcript_offset_accounts_for_transition(self):
        transcript={"segments":[{"words":[{"start":0,"end":1,"word":"词"}]}]}
        save_json(self.job/"transcript.json",transcript)
        plan={"segments":[{"source":"a","in":0,"out":2,"transition":{"duration":0.5}},{"source":"a","in":0,"out":2}]}
        with patch("make_subtitles._segment_source",return_value=self.job),patch("make_subtitles.analysis_dir",return_value=self.job):
            words,total=collect_words(plan)
        self.assertEqual(total,3.5);self.assertEqual(words[1]["start"],1.5)

if __name__ == "__main__":unittest.main()
