"""Keep an imported plain list in one editable PowerPoint placeholder."""
import base64
import hashlib
import copy
from xml.etree import ElementTree as ET
from zipfile import ZipFile

P = '{http://schemas.openxmlformats.org/presentationml/2006/main}'
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
SVG = '{http://www.w3.org/2000/svg}'
DATA = 'data-pptx-native-list-'


def plain_body(body):
    if body is None or body.tag != P+'txBody':
        return False
    allowed = set('bodyPr normAutofit noAutofit spAutoFit lstStyle p pPr r rPr defRPr endParaRPr t solidFill srgbClr schemeClr latin ea cs sym spcAft spcBef lnSpc spcPts spcPct buNone buChar buFont buFontTx buSzPct buSzTx buClr buClrTx tabLst tab'.split())
    allowed.update(f'lvl{i}pPr' for i in range(1,10))
    return all(e.tag.startswith(A) and e.tag[len(A):] in allowed and all(not k.startswith('{') for k in e.attrib) for e in list(body.iter())[1:])


def indexed_bodies(root):
    result = {}
    for shape in root.findall('./'+P+'cSld/'+P+'spTree/'+P+'sp'):
        ph = shape.find('./'+P+'nvSpPr/'+P+'nvPr/'+P+'ph')
        if ph is not None and ph.get('idx'):
            result[ph.get('idx')] = shape.find(P+'txBody')
    return result


def attach_native_lists(package, slide, layout, master, root):
    slots = [slot for slot in root if slot.get('data-pptx-binding')=='proxy' and all(c.tag==SVG+'text' for c in slot)]
    if not slots:
        return
    with ZipFile(package) as z:
        master_style = ET.fromstring(z.read(master['packagePart'])).find('./'+P+'txStyles/'+P+'bodyStyle')
        originals = indexed_bodies(ET.fromstring(z.read(slide['packagePart'])))
        layouts = indexed_bodies(ET.fromstring(z.read(layout['packagePart'])))
    for slot in slots:
        idx=slot.get('data-pptx-idx');body=originals.get(idx);layout_body=layouts.get(idx)
        if not plain_body(body) or not plain_body(layout_body):
            continue
        if master_style is not None:
            styles=layout_body.find(A+'lstStyle')
            if styles is not None:
                for level in master_style:
                    child=styles.find(level.tag)
                    if child is None:
                        styles.append(copy.deepcopy(level))
                    else:
                        for key,value in level.attrib.items():
                            child.attrib.setdefault(key,value)
                        for i,prop in enumerate(level):
                            if child.find(prop.tag) is None:
                                child.insert(min(i,len(child)),copy.deepcopy(prop))
        if not plain_body(layout_body):
            continue
        paragraphs=body.findall(A+'p')
        if len(paragraphs)<2 or len(paragraphs)!=len(slot):
            continue
        for para, line in zip(paragraphs,slot):
            text=''.join(n.text or '' for n in para.iter(A+'t'))
            if not text or not ''.join(line.itertext()).rstrip().endswith(text):
                break
        else:
            slot.set('data-pptx-binding','native-list')
            for name,value in [('body',body),('layout',layout_body)]:
                slot.set(DATA+name,base64.b64encode(ET.tostring(value)).decode('ascii'))


def fingerprint(slot):
    # Namespace-prefix independent, including authored formatting and placement.
    def node(el):
        return (el.tag,sorted(el.attrib.items()),el.text if el.text and el.text.strip() else '',[(node(c),c.tail if c.tail and c.tail.strip() else '') for c in el])
    return hashlib.sha256(repr([node(c) for c in slot]).encode()).hexdigest()


def seal_native_lists(root):
    for slot in root:
        if slot.get('data-pptx-binding')=='native-list':
            slot.set(DATA+'sha256',fingerprint(slot))
            original=copy.deepcopy(slot)
            for line in original:
                for leaf in line.iter():
                    if leaf.text and leaf.text.strip(): leaf.text='X'
            slot.set(DATA+'format',fingerprint(original))


def read_native_list(svg_path, element_id):
    slot=next(s for s in ET.parse(svg_path).getroot() if s.get('id')==element_id)
    edited = fingerprint(slot)!=slot.get(DATA+'sha256')
    result=[]
    for name in ('body','layout'):
        body=ET.fromstring(base64.b64decode(slot.get(DATA+name,''),validate=True))
        if not plain_body(body):
            raise ValueError('Unsupported native paragraph content')
        result.append(body)
    if edited:
        normalized=copy.deepcopy(slot)
        for line in normalized:
            for leaf in line.iter():
                if leaf.text and leaf.text.strip(): leaf.text='X'
        if fingerprint(normalized)!=slot.get(DATA+'format'):
            raise ValueError('Native list formatting changed in SVG. Use PowerPoint to edit its paragraph formatting.')
        for para, line in zip(result[0].findall(A+'p'),slot,strict=True):
            runs=list(para.iter(A+'t'))
            spans=[leaf.text for leaf in line.iter() if leaf.text and leaf.text.strip()]
            if len(spans)<len(runs) or not runs:
                raise ValueError('Native list run count changed')
            for run,text in zip(runs,spans[-len(runs):],strict=True):
                run.text=text
    return result
