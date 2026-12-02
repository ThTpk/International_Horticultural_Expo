"""OCR extracted page images with OpenThai (Nemotron-Parse) -> Markdown + block JSON.

Resumable: a page whose .json already exists is skipped. Supports batched generation.
"""
import argparse, json, os, sys, time, glob, traceback


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', required=True)
    ap.add_argument('--images', default='pages/*/*.jpg')
    ap.add_argument('--out', required=True)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--only', default='', help='comma list of basenames (no extension)')
    ap.add_argument('--batch', type=int, default=1)
    ap.add_argument('--pause', type=float, default=0.0,
                    help='idle seconds after each batch, to cap average GPU load')
    ap.add_argument('--duty', type=float, default=0.0,
                    help='target duty cycle 0-1; idles (1/duty - 1) x batch time after each batch')
    ap.add_argument('--max-new-tokens', type=int, default=8744)
    ap.add_argument('--device', default='cuda:0')
    args = ap.parse_args()

    model_dir = os.path.abspath(args.model)
    sys.path.insert(0, model_dir)

    import torch
    from PIL import Image
    from transformers import AutoModel, AutoProcessor, GenerationConfig
    from nemotron_parse.postprocessing import postprocess_document, PostprocessOptions

    # keep the form id (Thai: baeb por ror 4 / 5 / 6) that lives in the page header
    OPTS = PostprocessOptions(keep_page_headers_footers=True)
    PROMPT = '</s><s><predict_bbox><predict_classes><output_markdown><predict_text_in_pic>'

    dev = args.device if torch.cuda.is_available() else 'cpu'
    dtype = torch.bfloat16 if dev.startswith('cuda') else torch.float32
    print('device', dev, '| dtype', dtype, '| batch', args.batch, flush=True)

    model = AutoModel.from_pretrained(model_dir, trust_remote_code=True, dtype=dtype,
                                      local_files_only=True).to(dev).eval()
    proc = AutoProcessor.from_pretrained(model_dir, trust_remote_code=True, local_files_only=True)
    gcfg = GenerationConfig.from_pretrained(model_dir, trust_remote_code=True, local_files_only=True)
    gcfg.max_new_tokens = args.max_new_tokens
    gcfg.do_sample = False
    gcfg.num_beams = 1
    gcfg.repetition_penalty = 1.1

    files = sorted(glob.glob(args.images))
    if args.only:
        want = set(args.only.split(','))
        files = [f for f in files if os.path.splitext(os.path.basename(f))[0] in want]
    if args.limit:
        files = files[:args.limit]

    todo = []
    skipped = 0
    for f in files:
        stem = os.path.splitext(os.path.basename(f))[0]
        od = os.path.join(args.out, stem.split('_')[0])
        if os.path.exists(os.path.join(od, stem + '.json')):
            skipped += 1
        else:
            todo.append((f, stem, od))
    print('pages: %d total, %d already done, %d to run' % (len(files), skipped, len(todo)), flush=True)

    def save(stem, od, f, raw, size, secs):
        os.makedirs(od, exist_ok=True)
        doc = postprocess_document(raw, image_size=size, options=OPTS)
        # a run that hit the token ceiling never emits eos -> the page is cut short
        complete = raw.replace('<pad>', '').rstrip().endswith('</s>')
        rec = {'file': f.replace(os.sep, '/'), 'stem': stem, 'markdown': doc['markdown'],
               'blocks': doc['blocks'], 'warnings': doc.get('warnings', []),
               'complete': complete,
               'n_blocks': len(doc['blocks']), 'secs': round(secs, 2)}
        with open(os.path.join(od, stem + '.json'), 'w', encoding='utf-8') as fh:
            json.dump(rec, fh, ensure_ascii=False)
        with open(os.path.join(od, stem + '.md'), 'w', encoding='utf-8') as fh:
            fh.write(doc['markdown'])

    t_all = time.time()
    done = 0
    failed = []
    for i in range(0, len(todo), args.batch):
        chunk = todo[i:i + args.batch]
        t0 = time.time()
        try:
            imgs = [Image.open(f).convert('RGB') for f, _, _ in chunk]
            inputs = proc(images=imgs, text=[PROMPT] * len(imgs), return_tensors='pt',
                          add_special_tokens=False, padding=True).to(dev)
            with torch.inference_mode():
                out_ids = model.generate(**inputs, generation_config=gcfg)
            raws = proc.batch_decode(out_ids, skip_special_tokens=False)
            per = (time.time() - t0) / len(chunk)
            for (f, stem, od), raw, im in zip(chunk, raws, imgs):
                save(stem, od, f, raw, im.size, per)
            done += len(chunk)
            busy = time.time() - t0
            el = time.time() - t_all
            print('%s  %d/%d  %.1fs/page  elapsed %.0fs  eta %.0fm'
                  % (chunk[-1][1], done, len(todo), el / done, el,
                     (len(todo) - done) * (el / done) / 60), flush=True)
            idle = args.pause
            if args.duty > 0:
                idle = max(idle, busy * (1.0 / min(args.duty, 1.0) - 1.0))
            if idle > 0:
                time.sleep(idle)
        except Exception as e:
            print('BATCH FAIL', [c[1] for c in chunk], repr(e)[:200], flush=True)
            if dev.startswith('cuda'):
                torch.cuda.empty_cache()
            for f, stem, od in chunk:          # retry one by one
                try:
                    t1 = time.time()
                    im = Image.open(f).convert('RGB')
                    inputs = proc(images=[im], text=PROMPT, return_tensors='pt',
                                  add_special_tokens=False).to(dev)
                    with torch.inference_mode():
                        out_ids = model.generate(**inputs, generation_config=gcfg)
                    raw = proc.batch_decode(out_ids, skip_special_tokens=False)[0]
                    save(stem, od, f, raw, im.size, time.time() - t1)
                    done += 1
                except Exception as e2:
                    failed.append((stem, repr(e2)[:200]))
                    print('  FAIL', stem, repr(e2)[:200], flush=True)
                    if dev.startswith('cuda'):
                        torch.cuda.empty_cache()
    print('DONE done=%d skipped=%d failed=%d total_secs=%.0f'
          % (done, skipped, len(failed), time.time() - t_all), flush=True)
    for s, e in failed:
        print('  failed:', s, e)


if __name__ == '__main__':
    main()
