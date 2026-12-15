"""ATSG GRC Module 3 and Module 4 workbook engines.

Implements reviewer-gated write-back and point-scoped re-evaluation. Input
workbooks are always read-only; each successful operation returns a new XLSX.
"""
import io, re, json, copy, logging
from pathlib import Path
from datetime import date
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from fastapi.responses import StreamingResponse
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.utils import get_column_letter
from gemini_service import generate_gemini_response

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/compliance", tags=["ATSG Reviewer Engines"])

HUMAN_HEADERS = ["ATSG Version", "Control Number", "Rule Requirement", "Operation Requirement", "Submitted Documents", "AI Evaluation Comment - Rule", "Human Reviewer Comment - Rule", "AI Evaluation Comment - Operation", "Human Reviewer Comment - Operation", "Rule Assessment Status", "Operational Assessment Status", "Review Notes", "AI Proposed Feedback"]
STATUS_COLORS = {"CONFIRMED":"C6EFCE", "PARTIALLY CONFIRMED":"FFEB9C", "NOT CONFIRMED":"FFC7CE", "HUMAN REVIEW REQUIRED":"D9E1F2"}

def norm(x): return re.sub(r'[^a-z0-9]', '', str(x or '').lower())
def safe(x): return re.sub(r'[^A-Za-z0-9_-]+','_',str(x or '').strip()).strip('_') or 'Subsidiary'
def headers(ws): return {norm(c.value): c.column for c in ws[1] if c.value is not None}
def col(h, *names):
    for n in names:
        if norm(n) in h: return h[norm(n)]
    return None
def split_points(text):
    text=str(text or '')
    if not text.strip(): return []
    matches=list(re.finditer(r'(?m)(?:^|\n)\s*(\d+)\s*[.)]\s*', text))
    if not matches: return [text.strip()]
    out=[]
    for i,m in enumerate(matches):
        start=m.start(1)
        end=matches[i+1].start(1) if i+1<len(matches) else len(text)
        piece=text[start:end].rstrip('\r\n')
        out.append(piece)
    return out

def point_num(s, i):
    m=re.match(r'\s*(\d+)\s*[.)]', str(s))
    return int(m.group(1)) if m else i+1
def download(wb, filename):
    b=io.BytesIO(); wb.save(b); b.seek(0)
    return StreamingResponse(b, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition':f'attachment; filename="{filename}"'})
def load_xlsx(upload, content):
    if not upload.filename.lower().endswith('.xlsx'): raise HTTPException(400, f"{upload.filename}: upload an .xlsx workbook.")
    try: return load_workbook(io.BytesIO(content))
    except Exception as e: raise HTTPException(400, f"Could not open {upload.filename} as an Excel workbook: {e}")
async def bytes_of(upload):
    b=await upload.read()
    if not b: raise HTTPException(400, f"{upload.filename or 'Uploaded file'} is empty.")
    return b

def rich_negative_text(text):
    """Apply red only to negative phrases, retaining normal positive text."""
    patterns=[r"We are unable to confirm[^.]*\.?", r"We could not confirm[^.]*\.?", r"However, we are unable to confirm[^.]*\.?", r"No evidence was provided[^.]*\.?", r"Gap identified[^.]*\.?", r"Requirement not met[^.]*\.?"]
    spans=[]
    for pat in patterns:
        for m in re.finditer(pat,text,re.I): spans.append((m.start(),m.end()))
    spans.sort(); merged=[]
    for a,b in spans:
        if merged and a<=merged[-1][1]: merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
        else: merged.append((a,b))
    if not merged: return text
    rich=CellRichText(); pos=0
    normal=InlineFont(color="000000"); red=InlineFont(color="FF0000")
    for a,b in merged:
        if a>pos: rich.append(TextBlock(normal,text[pos:a]))
        rich.append(TextBlock(red,text[a:b])); pos=b
    if pos<len(text): rich.append(TextBlock(normal,text[pos:]))
    return rich

def rich_blue_points(points, changed_indexes):
    rich=CellRichText(); normal=InlineFont(color="000000"); blue=InlineFont(color="0070C0")
    for i,p in enumerate(points):
        if i: rich.append(TextBlock(normal,"\n"))
        rich.append(TextBlock(blue if i in changed_indexes else normal,str(p)))
    return rich

def status_from_points(points):
    if not points: return "NOT CONFIRMED"
    low=[str(p).lower() for p in points]
    if any("human review is required" in p or "conflicting information" in p or "requires human review" in p for p in low): return "HUMAN REVIEW REQUIRED"
    if any("partially confirmed" in p or "however, we are unable to confirm" in p or "however, we could not confirm" in p for p in low): return "PARTIALLY CONFIRMED"
    confirmed=[bool(re.search(r"confirmed from|confirmed based on|we could confirm",p,re.I)) for p in points]
    if all(confirmed): return "CONFIRMED"
    if not any(confirmed) and all(re.search(r"unable to confirm|could not confirm",p,re.I) for p in points): return "NOT CONFIRMED"
    if any(confirmed): return "PARTIALLY CONFIRMED"
    return "HUMAN REVIEW REQUIRED"

def replace_feedback_points(section_text, replacements):
    """Replace only numbered feedback items for changed requirement points."""
    text=str(section_text or '').strip()
    lines=text.splitlines() if text else []
    kept=[]; current=[]; current_num=None
    def flush():
        nonlocal current,current_num
        if current:
            if current_num not in replacements: kept.append('\n'.join(current))
            elif replacements[current_num]: kept.append(f"{current_num}. {replacements[current_num]}")
        current=[]; current_num=None
    for line in lines:
        m=re.match(r'^\s*(\d+)\s*[.)]\s*(.*)$',line)
        if m:
            flush(); current_num=int(m.group(1)); current=[line]
        elif current:
            current.append(line)
        else:
            kept.append(line)
    flush()
    for n,value in replacements.items():
        if value and not any(re.match(rf'^\s*{n}\s*[.)]',x) for x in kept): kept.append(f"{n}. {value}")
    result='\n'.join(x for x in kept if x.strip()).strip()
    return result or 'No feedback'

def section_value(feedback, section):
    m=re.search(rf"(?s)\[{re.escape(section)}\]\s*(.*?)(?=\n\[(?:Overview|Completion criteria|Rule criteria|Operational criteria)\]|$)",str(feedback or ""))
    return m.group(1).strip() if m else ""

def parse_control_meta(wb, fallback="Subsidiary"):
    text=" ".join(str(c or "") for sh in wb.worksheets[:2] for row in sh.iter_rows(min_row=1,max_row=min(sh.max_row,12),values_only=True) for c in row)
    def pick(pattern, default):
        m=re.search(pattern,text,re.I)
        return safe(m.group(1)) if m else default
    return pick(r"(?:ATSG\s*)?Version\s*[:=-]\s*([A-Za-z0-9._-]+)","Version"), pick(r"Region\s*[:=-]\s*([A-Za-z0-9 _-]+)","Region"), pick(r"Subsidiary(?: Name)?\s*[:=-]\s*([A-Za-z0-9 _-]+)",fallback)

def metadata_from_workbook(wb, version_fallback="Version", subsidiary_fallback="Subsidiary"):
    version,region,subsidiary=version_fallback,"Region",subsidiary_fallback
    found_version=found_region=found_subsidiary=False
    for sh in wb.worksheets:
        h=headers(sh)
        vc=col(h,'ATSG Version','Version'); rc=col(h,'Region','Region Name'); sc=col(h,'Subsidiary','Subsidiary Name','Entity','Entity Name')
        if sh.max_row>=2:
            if vc and sh.cell(2,vc).value not in (None,''):
                version=safe(sh.cell(2,vc).value); found_version=True
            if rc and sh.cell(2,rc).value not in (None,''):
                region=safe(sh.cell(2,rc).value); found_region=True
            if sc and sh.cell(2,sc).value not in (None,''):
                subsidiary=safe(sh.cell(2,sc).value); found_subsidiary=True
    pv,pr,ps=parse_control_meta(wb,subsidiary)
    if not found_region and pr!='Region': region=pr
    if not found_subsidiary and ps!=subsidiary_fallback: subsidiary=ps
    if not found_version and pv!='Version': version=pv
    return version,region,subsidiary

def filename_version(value):
    value=safe(value)
    return re.sub(r'^ATSG_', '', value, flags=re.I)

def identify_human_sheet(wb):
    for ws in wb.worksheets:
        h=headers(ws)
        if all(norm(x) in h for x in HUMAN_HEADERS): return ws,h
    raise HTTPException(400, "The reviewed workbook must contain the 13 Human Review columns.")

@router.post('/writeback')
async def approved_writeback(original_file: UploadFile=File(...), human_review_file: UploadFile=File(...)):
    """Module 3: only exact APPROVE decisions authorize their own assessment part."""
    original_bytes, review_bytes = await bytes_of(original_file), await bytes_of(human_review_file)
    original=load_xlsx(original_file, original_bytes); review=load_xlsx(human_review_file, review_bytes)
    hws,hh=identify_human_sheet(review)
    # Identify the original evaluation worksheet by required columns.
    target=None; th=None
    for ws in original.worksheets:
        h=headers(ws)
        if col(h,'Control Number','Control No.') and col(h,'Rule Assessment') and col(h,'Operational Assessment'):
            target,th=ws,h; break
    if target is None: raise HTTPException(400, "The original workbook must contain Control Number, Rule Assessment and Operational Assessment columns.")
    tc=col(th,'Control Number','Control No.'); tr=col(th,'Rule Assessment'); to=col(th,'Operational Assessment'); td=col(th,'Submitted Documents'); tf=col(th,'Feedback')
    lookup={str(target.cell(r,tc).value).strip():r for r in range(2,target.max_row+1) if target.cell(r,tc).value is not None}
    missing=[]; not_approved=[]; conflicts=[]; written_rule=written_op=0
    for r in range(2,hws.max_row+1):
        control=str(hws.cell(r,hh[norm('Control Number')]).value or '').strip()
        if not control: continue
        if control not in lookup: missing.append(control); continue
        dest=lookup[control]
        rule_dec=str(hws.cell(r,hh[norm('Human Reviewer Comment - Rule')]).value or '').strip()
        op_dec=str(hws.cell(r,hh[norm('Human Reviewer Comment - Operation')]).value or '').strip()
        rule_ok=rule_dec.upper()=='APPROVE' or bool(re.fullmatch(r'(?is)\s*(?:\d+\s*[.)]\s*(?:approve|approved|apporved|approced)\s*\n?\s*)+',rule_dec))
        op_ok=op_dec.upper()=='APPROVE' or bool(re.fullmatch(r'(?is)\s*(?:\d+\s*[.)]\s*(?:approve|approved|apporved|approced)\s*\n?\s*)+',op_dec))
        if not rule_ok and not op_ok:
            not_approved.append(control); continue
        if rule_ok:
            target.cell(dest,tr).value=hws.cell(r,hh[norm('AI Evaluation Comment - Rule')]).value; written_rule+=1
        if op_ok:
            target.cell(dest,to).value=hws.cell(r,hh[norm('AI Evaluation Comment - Operation')]).value; written_op+=1
        # Submitted documents only updated if at least one assessment part approved.
        if td:
            val=hws.cell(r,hh[norm('Submitted Documents')]).value
            if val is not None: target.cell(dest,td).value=val
        # Write feedback only for the approved assessment area. Prefer distinct columns;
        # if the source workbook has one combined feedback field, write only the approved section(s).
        fb=str(hws.cell(r,hh[norm('AI Proposed Feedback')]).value or '')
        rf=col(th,'Rule Feedback','Feedback - Rule','Rule Assessment Feedback')
        of=col(th,'Operation Feedback','Operational Feedback','Feedback - Operation','Operation Assessment Feedback')
        if rf and rule_ok:
            target.cell(dest,rf).value=section_value(fb,'Rule criteria')
        if of and op_ok:
            target.cell(dest,of).value=section_value(fb,'Operational criteria')
        if tf and not (rf or of):
            parts=[]
            if rule_ok: parts.append('[Rule criteria]\n'+section_value(fb,'Rule criteria'))
            if op_ok: parts.append('[Operational criteria]\n'+section_value(fb,'Operational criteria'))
            target.cell(dest,tf).value='\n'.join(parts)
        # Apply red only to negative wording; mixed positive/negative points use rich text.
        if rule_ok:
            cell=target.cell(dest,tr); cell.value=rich_negative_text(str(cell.value or ''))
        if op_ok:
            cell=target.cell(dest,to); cell.value=rich_negative_text(str(cell.value or ''))
    if written_rule+written_op==0:
        raise HTTPException(400, "No approved comments were found. Please type APPROVE in the applicable reviewer columns, save the workbook and upload it again.")
    review_version=safe(hws.cell(2,hh[norm('ATSG Version')]).value if hws.max_row>=2 else 'Version')
    version, region, subsidiary = metadata_from_workbook(original, review_version)
    review_stem=Path(human_review_file.filename or '').stem
    if subsidiary == 'Subsidiary' and 'Human_Review_Workbook' in review_stem:
        m=re.match(r'ATSG_[^_]+_(.+?)_Human_Review_Workbook(?:_R\d+)?$',review_stem,re.I)
        if m: subsidiary=safe(m.group(1))
    if region == 'Region':
        for sh in original.worksheets:
            rh=headers(sh); rc=col(rh,'Region','Region Name')
            if rc and sh.max_row>=2 and sh.cell(2,rc).value: region=safe(sh.cell(2,rc).value); break
    if missing:
        mws=original.create_sheet('Mapping Conflicts'); mws.append(['Control Number','Reason'])
        for number in sorted(set(missing)): mws.append([number,'Control Number not found in original Evaluation Workbook; no write-back performed.'])
    filename=f"ATSG_{filename_version(version)}_{region}_{subsidiary}_Evaluation_Updated.xlsx"
    response=download(original,filename)
    response.headers['X-Rule-Written']=str(written_rule)
    response.headers['X-Operation-Written']=str(written_op)
    response.headers['X-Unapproved-Controls']=','.join(sorted(set(not_approved)))
    response.headers['X-Mapping-Conflicts']=','.join(sorted(set(missing)))
    return response

def update_supporting_sheets(wb, ws, h, changed_controls):
    """Refresh summary and prune resolved point references without fabricating evidence."""
    # Rebuild Summary counts from the Human Review sheet.
    if 'Summary' in wb.sheetnames:
        sw=wb['Summary']; wb.remove(sw)
    sw=wb.create_sheet('Summary',1)
    sw.append(['Assessment Area','CONFIRMED','PARTIALLY CONFIRMED','NOT CONFIRMED','HUMAN REVIEW REQUIRED'])
    for area,status_name in [('RULE','Rule Assessment Status'),('OPERATION','Operational Assessment Status')]:
        counts={k:0 for k in STATUS_COLORS}
        for r in range(2,ws.max_row+1):
            value=str(ws.cell(r,h[norm(status_name)]).value or '').upper()
            if value in counts: counts[value]+=1
        sw.append([area,counts['CONFIRMED'],counts['PARTIALLY CONFIRMED'],counts['NOT CONFIRMED'],counts['HUMAN REVIEW REQUIRED']])
    # Keep unresolved support-sheet entries, remove entries for corrected points that are now confirmed.
    resolved=set()
    for control, areas in changed_controls.items():
        for area, details in areas.items():
            if status_from_points(details['points'])=='CONFIRMED':
                for idx in details['changed_indexes']: resolved.add((str(control),area.lower(),str(idx+1)))
    for sheet_name in ['Missing Evidence','Ambiguous Evidence']:
        if sheet_name not in wb.sheetnames: continue
        sh=wb[sheet_name]
        if sh.max_row<2: continue
        hh=headers(sh); cc=col(hh,'Control Number'); ac=col(hh,'Assessment Area'); pc=col(hh,'Requirement Point','Point')
        if not (cc and ac and pc): continue
        for rr in range(sh.max_row,1,-1):
            key=(str(sh.cell(rr,cc).value or '').strip(),str(sh.cell(rr,ac).value or '').lower(),str(sh.cell(rr,pc).value or '').strip())
            if key in resolved: sh.delete_rows(rr,1)
    # Add corrected points that still have gaps to the supporting registers.
    if 'Missing Evidence' in wb.sheetnames:
        sh=wb['Missing Evidence']
        for control,areas in changed_controls.items():
            for area,details in areas.items():
                for point_number,feedback_text in details['feedback'].items():
                    point_text=next((p for i,p in enumerate(details['points']) if point_num(p,i)==point_number),'')
                    if feedback_text and status_from_points([point_text]) in ('PARTIALLY CONFIRMED','NOT CONFIRMED'):
                        sh.append([control,area,point_number,point_text,feedback_text])
    if 'Ambiguous Evidence' in wb.sheetnames:
        sh=wb['Ambiguous Evidence']
        for control,areas in changed_controls.items():
            for area,details in areas.items():
                for idx in details['changed_indexes']:
                    point_text=details['points'][idx]
                    if status_from_points([point_text])=='HUMAN REVIEW REQUIRED':
                        sh.append([control,area,idx+1,'',point_text,'Reviewer-directed conclusion requires human judgment.'])
    # Ensure any corrected point now requiring human judgment appears in the review sheet.
    if 'Controls for Human Review' in wb.sheetnames:
        sh=wb['Controls for Human Review']; hh=headers(sh)
        cc=col(hh,'Control Number'); ac=col(hh,'Assessment Area')
        if cc and ac:
            for rr in range(sh.max_row,1,-1):
                ctl=str(sh.cell(rr,cc).value or '').strip(); area=str(sh.cell(rr,ac).value or '').lower()
                if ctl in changed_controls and area in {a.lower() for a in changed_controls[ctl]}:
                    details=changed_controls[ctl][next(a for a in changed_controls[ctl] if a.lower()==area)]
                    if status_from_points(details['points'])!='HUMAN REVIEW REQUIRED': sh.delete_rows(rr,1)
        for control,areas in changed_controls.items():
            for area,details in areas.items():
                if status_from_points(details['points'])=='HUMAN REVIEW REQUIRED':
                    sh.append([control,area,'Reviewer-directed correction still requires human judgment.','See revised AI evaluation comment.'])

@router.post('/reevaluate')
async def reviewer_reevaluate(human_review_file: UploadFile=File(...), evidence_files: list[UploadFile]=File(default=[]), continue_without_evidence: bool=Form(False)):
    """Module 4: AI re-evaluation scoped only to reviewer-instructed points."""
    from evidence_checker import extract_evidence
    data=await bytes_of(human_review_file); wb=load_xlsx(human_review_file,data); ws,h=identify_human_sheet(wb)
    evidence=[]
    for f in evidence_files:
        raw=await f.read()
        if raw:
            try: evidence.append({'filename':f.filename,'text':extract_evidence(f.filename,raw).get('text','')})
            except Exception: evidence.append({'filename':f.filename,'text':''})
    if len(evidence)>50: raise HTTPException(400,'Maximum 50 evidence files are allowed.')
    changed=[]; held=[]; unclear=[]; log_rows=[]; status_changes=[]; corrected_feedback={}; corrected_by_control={}; original_round=2
    for r in range(2,ws.max_row+1):
        control=str(ws.cell(r,h[norm('Control Number')]).value or '').strip()
        if not control: continue
        for area, ai_name, human_name, status_name, req_name in [
            ('Rule','AI Evaluation Comment - Rule','Human Reviewer Comment - Rule','Rule Assessment Status','Rule Requirement'),
            ('Operation','AI Evaluation Comment - Operation','Human Reviewer Comment - Operation','Operational Assessment Status','Operation Requirement')]:
            ai_col=h[norm(ai_name)]; human_col=h[norm(human_name)]; status_col=h[norm(status_name)]; req_col=h[norm(req_name)]
            original_text=str(ws.cell(r,ai_col).value or ''); reviewer=str(ws.cell(r,human_col).value or '').strip()
            if not reviewer: continue
            ai_points=split_points(original_text); req_points=split_points(ws.cell(r,req_col).value)
            if not ai_points: continue
            # parse numbered reviewer point comments; unnumbered comment applies to all points
            reviewer_points=split_points(reviewer)
            comm_matches=bool(reviewer_points and re.match(r'^\s*\d+\s*[.)]',reviewer_points[0]))
            comments={point_num(p,i):re.sub(r'^\s*\d+\s*[.)]\s*','',p).strip() for i,p in enumerate(reviewer_points)} if comm_matches else {}
            if not comm_matches: comments={i+1:reviewer for i in range(len(ai_points))}
            comment_text_by_num={point_num(p,i):p for i,p in enumerate(reviewer_points)} if comm_matches else {i+1:reviewer for i in range(len(ai_points))}
            new_points=list(ai_points); point_changed=False; changed_indexes=set(); revised_feedback={}; revised_completion={}
            for i, old in enumerate(ai_points):
                n=point_num(old,i); comment=comments.get(n)
                if comment is None: continue
                low=comment.lower().strip()
                if re.fullmatch(r'(approve|approved|ok|apporved|approced)[.! ]*',low):
                    continue
                if re.fullmatch(r'(hold|hold for now|blank)[.! ]*',low) or (low in ('not applicable','n/a') and str(ws.cell(r,req_col).value or '').strip().lower() in ('n/a','not applicable')):
                    held.append(f'{control}-{area}-{n}'); log_rows.append([control,area,n,comment,'Held',old,old,ws.cell(r,status_col).value,ws.cell(r,status_col).value,'']); continue
                if not any(x in low for x in ['confirm','consider','recheck','re-verify','correct','reject','evidence','response','responded','change','reference','review']):
                    unclear.append(f'{control}-{area}-{n}'); log_rows.append([control,area,n,comment,'Unclear',old,old,ws.cell(r,status_col).value,ws.cell(r,status_col).value,'']); continue
                req=req_points[i] if i<len(req_points) else ''
                needs_evidence=any(x in low for x in ['recheck','re-verify','new evidence','against evidence','check the evidence','reference'])
                if needs_evidence and not evidence:
                    if not continue_without_evidence:
                        raise HTTPException(400, f"Control {control}, {area} Point {n} requires evidence for recheck. Please upload only the specific evidence requested by the reviewer, or choose to continue without it after this request.")
                    log_rows.append([control,area,n,comment,'Evidence not available',old,old,ws.cell(r,status_col).value,ws.cell(r,status_col).value,'Requested evidence was not provided after the one-time request. Original point retained.'])
                    continue
                prompt=("You are the ATSG GRC re-evaluator. Correct ONLY this one requirement point. Preserve Rule vs Operation logic. Do not invent evidence or references. Reviewer decision is final, but flag contradictions in a separate note. Treat reviewer statements as reviewer-recorded confirmation, never as submitted evidence. Return JSON with revised_comment, conclusion (CONFIRMED/PARTIALLY CONFIRMED/NOT CONFIRMED/HUMAN REVIEW REQUIRED), feedback (only if point remains partial/negative), completion_criteria, reviewer_instruction_note.\n"+
                    f"Assessment area: {area}\nRequirement point: {req}\nOriginal AI point: {old}\nReviewer comment: {comment}\nEvidence files: {json.dumps(evidence,ensure_ascii=False)[:30000]}\n")
                try:
                    raw=await generate_gemini_response(prompt)
                    obj=json.loads(re.search(r'\{.*\}',raw,re.S).group(0))
                    revised=str(obj.get('revised_comment') or '').strip()
                    if not revised: raise ValueError('Empty revised point')
                except Exception as ex:
                    log_rows.append([control,area,n,comment,'Evidence not available' if not evidence else 'Unclear',old,old,ws.cell(r,status_col).value,ws.cell(r,status_col).value,str(ex)])
                    continue
                new_points[i]=revised; point_changed=True; changed_indexes.add(i); changed.append(f'{control}-{area}-{n}')
                revised_feedback[n]=str(obj.get('feedback') or '').strip()
                revised_completion[n]=str(obj.get('completion_criteria') or '').strip()
                note=str(obj.get('reviewer_instruction_note') or '').strip()
                log_rows.append([control,area,n,comment,'Corrected',old,revised,ws.cell(r,status_col).value,obj.get('conclusion',''),note])
                cur=str(ws.cell(r,h[norm('Review Notes')]).value or '')
                correction_note=f'Corrected {area} Point {n} based on reviewer instruction.'
                ws.cell(r,h[norm('Review Notes')]).value=(cur+'\n' if cur else '')+correction_note
                if note:
                    cur=str(ws.cell(r,h[norm('Review Notes')]).value or '')
                    ws.cell(r,h[norm('Review Notes')]).value=cur+'\nReviewer instruction note: '+note
            for extra_number, extra_comment in comments.items():
                if extra_number < 1 or extra_number > len(ai_points):
                    unclear.append(f'{control}-{area}-{extra_number}')
                    log_rows.append([control,area,extra_number,extra_comment,'Unclear','', '',ws.cell(r,status_col).value,ws.cell(r,status_col).value,'Reviewer numbering does not match the AI assessment points.'])
            # Rebuild reviewer column point-by-point, retaining the original reviewer text
            # for approved/held/blank/unclear points and leaving only the point number for corrected points.
            revised_human=[]
            if not comm_matches and not changed_indexes:
                # Unnumbered approval/hold/unclear instruction is retained verbatim.
                ws.cell(r,human_col).value=reviewer
            else:
                for i,p in enumerate(ai_points):
                    n=point_num(p,i)
                    if i in changed_indexes: revised_human.append(f"{n}.")
                    elif n in comment_text_by_num: revised_human.append(comment_text_by_num[n])
                    else: revised_human.append("")
                ws.cell(r,human_col).value="\n".join(x for x in revised_human if x is not None)
            if point_changed:
                ws.cell(r,ai_col).value=rich_blue_points(new_points,changed_indexes)
                old_status=str(ws.cell(r,status_col).value or '')
                new_status=status_from_points(new_points)
                ws.cell(r,status_col).value=new_status
                ws.cell(r,status_col).fill=PatternFill('solid',fgColor=STATUS_COLORS[new_status])
                status_changes.append(f'{control} {area}: {old_status} to {new_status}')
                corrected_by_control.setdefault(control,{})[area]={'feedback':revised_feedback,'points':new_points,'changed_indexes':changed_indexes}
                # Preserve the four-section layout and locked-point feedback. Replace only the
                # changed area's feedback items using the AI's point-specific correction.
                fbcol=h[norm('AI Proposed Feedback')]; fb=str(ws.cell(r,fbcol).value or '')
                overview=section_value(fb,'Overview'); completion=section_value(fb,'Completion criteria')
                rule_fb=section_value(fb,'Rule criteria'); op_fb=section_value(fb,'Operational criteria')
                replacements={}
                for point_number, feedback_text in revised_feedback.items():
                    point_text=next((p for i,p in enumerate(new_points) if point_num(p,i)==point_number), '')
                    point_status=status_from_points([point_text])
                    replacements[point_number]=feedback_text if point_status in ('PARTIALLY CONFIRMED','NOT CONFIRMED','HUMAN REVIEW REQUIRED') else ''
                if area=='Rule': rule_fb=replace_feedback_points(rule_fb,replacements)
                else: op_fb=replace_feedback_points(op_fb,replacements)
                if area=='Rule': overview=f"Rule assessment: {new_status}. Operation assessment: {ws.cell(r,h[norm('Operational Assessment Status')]).value}."
                else: overview=f"Rule assessment: {ws.cell(r,h[norm('Rule Assessment Status')]).value}. Operation assessment: {new_status}."
                completion_items=[v for v in revised_completion.values() if v]
                if completion_items: completion='\n'.join(completion_items)
                elif all(status_from_points([p])=='CONFIRMED' for p in new_points): completion='No feedback'
                elif not completion: completion='Review the remaining partial or unconfirmed points listed below.'
                ws.cell(r,fbcol).value='[Overview]\n'+overview+'\n[Completion criteria]\n'+completion+'\n[Rule criteria]\n'+(rule_fb or 'No feedback')+'\n[Operational criteria]\n'+(op_fb or 'No feedback')
    if not changed and not any(row[4] == 'Evidence not available' for row in log_rows):
        raise HTTPException(400,'No comments requiring re-evaluation were found. If all points are approved, select Module 3.')
    update_supporting_sheets(wb, ws, h, corrected_by_control)
    # Add/rebuild Re-evaluation Log sheet.
    if 'Re-evaluation Log' in wb.sheetnames: del wb['Re-evaluation Log']
    lw=wb.create_sheet('Re-evaluation Log'); lw.append(['Control Number','Assessment Area','Point','Reviewer Comment','Action','Previous AI Comment','Revised AI Comment','Previous Status','Revised Status','Reviewer instruction note'])
    for row in log_rows: lw.append(row)
    for sh in wb.worksheets:
        sh.freeze_panes='A2'; sh.auto_filter.ref=sh.dimensions
        for c in sh[1]: c.font=Font(bold=True,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='17365D')
        for c in sh.columns:
            letter=get_column_letter(c[0].column); sh.column_dimensions[letter].width=min(max(max(len(str(x.value or '')) for x in c[:min(len(c),80)])+2,14),55)
    version, region, entity = metadata_from_workbook(wb, safe(ws.cell(2,h[norm('ATSG Version')]).value if ws.max_row>=2 else 'Version'))
    stem=Path(human_review_file.filename or '').stem
    if entity=='Subsidiary' and 'Human_Review_Workbook' in stem:
        m=re.match(r'ATSG_[^_]+_(.+?)_Human_Review_Workbook(?:_R\d+)?$',stem,re.I)
        if m: entity=safe(m.group(1))
    if entity=='Subsidiary': raise HTTPException(400,'Subsidiary name could not be found in the reviewed workbook or its filename. Please provide the subsidiary name in the workbook and upload it again.')
    rounds=[int(x) for sh in wb.worksheets for row in sh.iter_rows(values_only=True) for v in row if isinstance(v,str) for x in re.findall(r'\bR(\d+)\b',v)]
    rounds += [int(x) for x in re.findall(r'R(\d+)',Path(human_review_file.filename or '').stem,re.I)]
    next_round=max(rounds+[1])+1
    filename=f'ATSG_{filename_version(version)}_{entity}_Human_Review_Workbook_R{next_round}.xlsx'
    response=download(wb,filename)
    response.headers['X-Corrected-Points']=str(len(changed))
    response.headers['X-Corrected-Controls']=str(len(set(x.split('-')[0] for x in changed)))
    response.headers['X-Status-Changes']='; '.join(status_changes)
    response.headers['X-Held-Unclear']=','.join(sorted(set(held+unclear)))
    response.headers['X-Flagged-Controls']=','.join(sorted(set(x.split('-')[0] for x in unclear)))
    return response
