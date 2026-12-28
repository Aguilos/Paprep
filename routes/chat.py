import os
import uuid
import json
import re
import zipfile
import xml.etree.ElementTree as ET
from difflib import get_close_matches
from flask import Blueprint, request, render_template, jsonify, session, redirect, url_for, flash, current_app
from flask_login import current_user, login_required
from app import db, csrf, socketio
from models import ClinicMessage, Clinic, User, ClinicAccount, FEVER_WARNING_FIELDS
from datetime import datetime
from werkzeug.utils import secure_filename
from sqlalchemy.engine import make_url

chat_bp = Blueprint('chat', __name__, url_prefix='/chat')

ALLOWED_FILE_EXTENSIONS = {'pdf', 'doc', 'docx', 'txt', 'xls', 'xlsx', 'zip'}
ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

_CHATBOT_MODULE_SOURCES = {
    'nutrition': 'Nutrition.pptx',
    'nutrition_tagalog': 'Nutrition_Tagalog.pptx',
    'parenting': 'Parenting.pptx',
    'parenting_tagalog': 'Parenting_Tagalog.pptx',
    'safety': 'Safety.pptx',
    'safety_tagalog': 'Safety_Tagalog.pptx',
}
_CHATBOT_DEPLOYMENT_MARKERS = (
    'VERCEL',
    'VERCEL_ENV',
    'AWS_LAMBDA_FUNCTION_NAME',
    'WEBSITE_SITE_NAME',
    'WEBSITE_INSTANCE_ID',
    'K_SERVICE',
    'DYNO',
    'RENDER',
    'RAILWAY_ENVIRONMENT',
    'FLY_APP_NAME',
)
_CHATBOT_DANGER_PHRASES = (
    'non-blanching rash', 'rash that does not fade', 'rash does not fade',
    'bulging soft spot', 'bulging fontanelle', 'neck stiffness', 'stiff neck',
    'seizure', 'convulsion', 'difficulty breathing', 'trouble breathing',
    'hard to breathe', 'cannot breathe', "can't breathe", 'not breathing',
    'stopped breathing', 'blue lips', 'unconscious', 'cannot wake',
    "can't wake", 'unresponsive', 'blood in stool', 'bloody stool',
    'severe dehydration', 'hindi makahinga', 'hirap huminga',
    'nahihirapang huminga', 'hirap siyang huminga', 'hindi humihinga',
    'tumigil huminga', 'kombulsyon', 'pangingisay', 'seizure',
    'hindi magising', 'walang malay', 'matigas ang leeg',
    'paninigas ng leeg', 'umbok ang bumbunan', 'nakaumbok ang bumbunan',
    'pantal na hindi nawawala kapag pinisil',
    'dugo sa dumi', 'madugong dumi', 'matinding dehydration',
)
_CHATBOT_TAGALOG_MARKERS = (
    'hindi makahinga', 'hirap huminga', 'nahihirapang huminga',
    'hindi humihinga', 'tumigil huminga', 'kombulsyon', 'pangingisay',
    'hindi magising', 'walang malay', 'matigas ang leeg',
    'paninigas ng leeg', 'umbok ang bumbunan', 'nakaumbok ang bumbunan',
    'pantal na hindi nawawala kapag pinisil', 'dugo sa dumi',
    'madugong dumi', 'matinding dehydration',
)
_CHATBOT_STOP_WORDS = {
    'a', 'about', 'an', 'and', 'are', 'before', 'can', 'child', 'children',
    'do', 'for', 'from', 'have', 'how', 'i', 'in', 'is', 'it', 'me', 'my',
    'of', 'on', 'or', 'parent', 'parents', 'should', 'the', 'to', 'what',
    'when', 'where', 'which', 'who', 'why', 'with', 'would', 'you', 'your',
    'baby', 'babies', 'infant', 'infants', 'newborn', 'newborns', 'kid',
    'kids', 'toddler', 'toddlers',
}
_CHATBOT_TERM_ALIASES = {
    'solids': 'solid',
    'solidong': 'solid',
    'foods': 'food',
    'starting': 'start',
    'started': 'start',
    'introduce': 'start',
    'introducing': 'start',
    'complementary': 'solid',
    'magsimula': 'start',
    'simulan': 'start',
    'pagkain': 'food',
}


def _chatbot_test_modules_enabled():
    if not current_app.config.get('CHATBOT_LOCAL_TEST_MODE'):
        return False
    if not (current_app.testing or current_app.debug):
        return False
    environment = os.environ.get('PAPREP_ENVIRONMENT', '').casefold()
    if environment and environment not in {'local', 'development', 'test'}:
        return False
    if any(os.environ.get(marker) for marker in _CHATBOT_DEPLOYMENT_MARKERS):
        return False
    try:
        return make_url(current_app.config['SQLALCHEMY_DATABASE_URI']).drivername == 'sqlite'
    except (KeyError, TypeError, ValueError):
        current_app.logger.exception('Unable to verify local chatbot test database')
        return False


def _chatbot_module_policy():
    policy_path = current_app.config.get('CHATBOT_MODULE_POLICY_PATH')
    if not policy_path:
        current_app.logger.error('Chatbot module policy path is not configured')
        return [], False
    try:
        with open(policy_path, encoding='utf-8') as policy_file:
            policy = json.load(policy_file)
    except (OSError, ValueError):
        current_app.logger.exception('Unable to load chatbot module policy')
        return [], False
    if not isinstance(policy, dict):
        current_app.logger.error('Chatbot module policy must be a JSON object')
        return [], False

    registry_path = os.path.join(
        current_app.config.get('GIVEN_MODULES_FOLDER', ''),
        'manifest.json',
    )
    try:
        with open(registry_path, encoding='utf-8') as manifest_file:
            registry = json.load(manifest_file)
    except (OSError, ValueError):
        current_app.logger.exception('Unable to load built-in module manifest')
        return [], False
    if not isinstance(registry, dict):
        current_app.logger.error('Built-in module manifest must be a JSON object')
        return [], False

    approved_ids = policy.get('approved_module_ids', [])
    if not isinstance(approved_ids, list) or any(not isinstance(item, str) for item in approved_ids):
        current_app.logger.error('approved_module_ids must be a JSON array of strings')
        return [], False
    active_ids = [module_id for module_id in approved_ids if module_id in registry]
    invalid_ids = set(approved_ids) - set(active_ids)
    if invalid_ids:
        current_app.logger.error('Ignoring unknown approved chatbot module IDs: %s', sorted(invalid_ids))

    is_test_content = False
    if _chatbot_test_modules_enabled():
        test_ids = policy.get('local_test_module_ids', [])
        if isinstance(test_ids, list) and all(isinstance(item, str) for item in test_ids):
            active_ids = [module_id for module_id in test_ids if module_id in registry]
            is_test_content = bool(active_ids)
        else:
            current_app.logger.error('local_test_module_ids must be a JSON array of strings')
            active_ids = []

    return [
        {
            'id': module_id,
            'title': registry[module_id].get('title', module_id),
            'language': registry[module_id].get('lang', 'en'),
            'slides': registry[module_id].get('slides', []),
        }
        for module_id in active_ids
        if module_id in _CHATBOT_MODULE_SOURCES
    ], is_test_content


def _chatbot_source_slides(module):
    source_name = _CHATBOT_MODULE_SOURCES.get(module['id'])
    if not source_name:
        return []
    source_path = os.path.join(current_app.config['UPLOAD_FOLDER'], source_name)
    try:
        with zipfile.ZipFile(source_path) as source_file:
            slide_names = sorted(
                (
                    name for name in source_file.namelist()
                    if re.fullmatch(r'ppt/slides/slide\d+\.xml', name)
                ),
                key=lambda name: int(re.search(r'slide(\d+)', name).group(1)),
            )
            slides = []
            for name in slide_names:
                root = ET.fromstring(source_file.read(name))
                text = ' '.join(
                    node.text.strip()
                    for node in root.iter()
                    if node.tag.endswith('}t') and node.text and node.text.strip()
                )
                if text:
                    number = int(re.search(r'slide(\d+)', name).group(1))
                    slides.append({'number': number, 'text': text})
            return slides
    except (OSError, zipfile.BadZipFile, ET.ParseError):
        current_app.logger.exception(
            'Unable to read chatbot module source (module_id=%s)', module['id']
        )
        return []


def _chatbot_terms(text):
    terms = set()
    for token in re.findall(r'[^\W_]+', (text or '').casefold(), flags=re.UNICODE):
        token = _CHATBOT_TERM_ALIASES.get(token, token)
        if len(token) > 1 and token not in _CHATBOT_STOP_WORDS and not token.isdecimal():
            terms.add(token)
    return terms


def _retrieve_chatbot_sources(text, modules):
    query_terms = _chatbot_terms(text)
    matches = []
    for module in modules:
        for slide in _chatbot_source_slides(module):
            slide_terms = _chatbot_terms(slide['text'])
            overlap = query_terms & slide_terms
            if not overlap:
                continue
            slide_number = slide['number']
            slide_manifest = module['slides'][slide_number - 1] if slide_number <= len(module['slides']) else {}
            slide_title = slide_manifest.get('alt', '').strip()
            slide_title = re.sub(r',?\s*slide\s+\d+\s+of\s+\d+\s*$', '', slide_title, flags=re.IGNORECASE)
            matches.append({
                'module_id': module['id'],
                'module_title': module['title'],
                'language': module['language'],
                'slide_number': slide_number,
                'slide_title': slide_title or f"Slide {slide_number}",
                'text': slide['text'],
                'score': len(overlap),
            })
    matches.sort(key=lambda item: (-item['score'], item['module_id'], item['slide_number']))
    return matches[:3]


def _chatbot_emergency_reply(text):
    normalized = ' '.join((text or '').casefold().split())
    tracker_warning_phrases = [label for _, label in FEVER_WARNING_FIELDS]
    matched = [
        phrase for phrase in (*_CHATBOT_DANGER_PHRASES, *tracker_warning_phrases)
        if phrase in normalized
    ]
    if not matched:
        return None

    tagalog = any(phrase in normalized for phrase in _CHATBOT_TAGALOG_MARKERS)
    if tagalog:
        message = (
            '🚨 **Babala sa emergency:** Ang senyas na binanggit ay nangangailangan ng agarang tulong. '
            'Tumawag sa 911 o pumunta agad sa pinakamalapit na Emergency Room. Huwag maghintay na '
            'gumaling ito o matapos ang pag-log. Kung may seizure, ilayo ang mga matitigas na bagay at '
            'huwag maglagay ng anuman sa bibig ng bata.'
        )
    else:
        message = (
            '🚨 **Emergency warning:** The sign you described needs immediate medical attention. '
            'Call 911 or go to the nearest Emergency Room now. Do not wait for symptoms to improve '
            'or finish logging. If a seizure is occurring, clear nearby hard objects and do not put '
            'anything in the child’s mouth.'
        )
    message += '\n\n**Pending pediatrician review.** This fixed safety response is based on the PaPrep tracker’s emergency warning signs.'
    return message


FEATURE_REGISTRY = {
    'dashboard': {
        'name': 'Dashboard',
        'url': '/dashboard',
        'keywords': ('dashboard', 'home', 'overview', 'main page', 'summary'),
        'steps': (
            'Review your active child and the latest updates.',
            'Choose a module or tracker from the quick actions.',
            'Use the sidebar to move to another PaPrep feature.',
        ),
    },
    'learning-modules': {
        'name': 'Learning Modules',
        'url': '/modules/',
        'keywords': ('learning', 'module', 'modules', 'lesson', 'lessons', 'course', 'courses', 'parenting', 'nutrition', 'safety', 'parenting lessons', 'nutrition lessons', 'safety lessons'),
        'steps': (
            'Choose Parenting, Nutrition, or Safety.',
            'Open a module to read its guide and available quiz.',
            'Use Start, Continue, or Review to manage your progress.',
        ),
    },
    'common-ailments': {
        'name': 'Common Ailments Tracker',
        'url': '/fever-tracker',
        'keywords': ('fever', 'fever tracker', 'temperature', 'temperature log', 'temp log', 'tracker', 'cough', 'cold', 'diarrhea', 'common ailments', 'symptoms', 'symptom checklist'),
        'steps': (
            'Choose Fever, Cough & Colds, or Diarrhea.',
            'Enter the details for the symptom you want to record.',
            'Save the entry and review the monitoring guidance.',
        ),
    },
    'health-checklist': {
        'name': 'Health Checklist',
        'url': '/health-checklist',
        'keywords': ('health checklist', 'daily checklist', 'nutrition tracker', 'meal tracker', 'feeding checklist', 'daily health', 'tracker'),
        'steps': (
            'Review the checklist for your active child.',
            'Mark the completed nutrition and health items.',
            'Save your progress and return later for an updated checklist.',
        ),
    },
    'find-a-clinic': {
        'name': 'Find a Clinic',
        'url': '/clinics/',
        'keywords': ('clinic', 'clinics', 'hospital', 'doctor', 'pediatrician', 'nearby care', 'medical center', 'find care'),
        'steps': (
            'Search the map or list for a nearby clinic.',
            'Open a clinic to view its profile and schedule.',
            'Use the available contact or registration actions.',
        ),
    },
    'parent-community': {
        'name': 'Parent Community',
        'url': '/forum/',
        'keywords': ('forum', 'community', 'discussion', 'discussions', 'parent community', 'parent group'),
        'steps': (
            'Browse discussions by topic.',
            'Open a post to read replies and share a response.',
            'Start a discussion when you have a question or experience to share.',
        ),
    },
    'add-child': {
        'name': 'Add Child Profile',
        'url': '/children/create',
        'keywords': ('add child', 'child profile', 'create child', 'new child', 'register child', 'child details'),
        'steps': (
            'Enter your child’s name and basic details.',
            'Review the information before saving.',
            'Use the child switcher to view that child’s personalized content.',
        ),
    },
}
for _feature_id, _feature in FEATURE_REGISTRY.items():
    _feature['id'] = _feature_id


def match_feature_request(text):
    """Return a clear feature match, possible matches, or no match."""
    normalized = ' '.join((text or '').lower().split())
    if not normalized:
        return {'match': None, 'matches': []}

    request_words = normalized.split()
    scored = []
    for feature_id, feature in FEATURE_REGISTRY.items():
        score = 0
        for keyword in feature['keywords']:
            keyword_words = keyword.split()
            if keyword in normalized:
                score += 3 + len(keyword_words)
                continue

            if all(
                get_close_matches(word, request_words, n=1, cutoff=0.8)
                for word in keyword_words
                if len(word) >= 4
            ):
                score += 2 + len(keyword_words)
        if score:
            scored.append((score, feature_id))

    if not scored:
        return {'match': None, 'matches': []}

    scored.sort(reverse=True)
    top_score = scored[0][0]
    top_matches = [feature_id for score, feature_id in scored if score == top_score]
    if len(top_matches) == 1:
        return {'match': top_matches[0], 'matches': top_matches}
    return {'match': None, 'matches': top_matches[:3]}


def _allowed(filename, allowed_set):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in allowed_set


@chat_bp.route('/upload', methods=['POST'])
@login_required
def upload_attachment():
    """Handle file or image attachment uploads for clinic chat."""
    clinic_id = request.form.get('clinic_id')
    upload_type = request.form.get('upload_type', 'file')  # 'image' or 'file'
    file = request.files.get('attachment')

    if not clinic_id or not file or file.filename == '':
        return jsonify({'error': 'clinic_id and attachment file required'}), 400

    clinic = Clinic.query.get(clinic_id)
    if not clinic:
        return jsonify({'error': 'clinic not found'}), 404

    allowed_set = ALLOWED_IMAGE_EXTENSIONS if upload_type == 'image' else ALLOWED_FILE_EXTENSIONS
    if not _allowed(file.filename, allowed_set):
        allowed_str = ', '.join(sorted(allowed_set))
        return jsonify({'error': f'File type not allowed. Accepted: {allowed_str}'}), 400

    upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'chat')
    os.makedirs(upload_dir, exist_ok=True)

    ext = file.filename.rsplit('.', 1)[1].lower()
    unique_name = f"{uuid.uuid4().hex}.{ext}"
    save_path = os.path.join(upload_dir, unique_name)
    file.save(save_path)

    relative_url = f"/static/uploads/chat/{unique_name}"

    msg = ClinicMessage(
        clinic_id=int(clinic_id),
        user_id=current_user.id,
        sender='user',
        text=None,
        attachment_url=relative_url,
        attachment_type=upload_type,
        created_at=datetime.utcnow()
    )
    db.session.add(msg)
    db.session.commit()

    payload = msg.to_dict()
    try:
        room = f"chat_{clinic.id}_{current_user.id}"
        clinic_room = f"clinic_{clinic.id}"
        socketio.emit('chat_message', {'clinic_id': clinic.id, 'user_id': current_user.id, 'message': payload}, room=room)
        socketio.emit('unread_update', {'clinic_id': clinic.id, 'user_id': current_user.id, 'last_message': payload}, room=clinic_room)
    except Exception:
        pass

    return jsonify({'ok': True, 'message': payload})


@chat_bp.route('/upload_reply', methods=['POST'])
def upload_reply_attachment():
    """Handle file or image attachment uploads from clinic staff side."""
    clinic_account_id = session.get('clinic_account_id')
    if not clinic_account_id:
        return jsonify({'error': 'clinic login required'}), 403

    clinic = Clinic.query.filter_by(clinic_account_id=clinic_account_id).first()
    if not clinic:
        return jsonify({'error': 'clinic not found'}), 404

    user_id = request.form.get('user_id')
    upload_type = request.form.get('upload_type', 'file')
    file = request.files.get('attachment')

    if not user_id or not file or file.filename == '':
        return jsonify({'error': 'user_id and attachment file required'}), 400

    allowed_set = ALLOWED_IMAGE_EXTENSIONS if upload_type == 'image' else ALLOWED_FILE_EXTENSIONS
    if not _allowed(file.filename, allowed_set):
        allowed_str = ', '.join(sorted(allowed_set))
        return jsonify({'error': f'File type not allowed. Accepted: {allowed_str}'}), 400

    upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'chat')
    os.makedirs(upload_dir, exist_ok=True)

    ext = file.filename.rsplit('.', 1)[1].lower()
    unique_name = f"{uuid.uuid4().hex}.{ext}"
    save_path = os.path.join(upload_dir, unique_name)
    file.save(save_path)

    relative_url = f"/static/uploads/chat/{unique_name}"

    msg = ClinicMessage(
        clinic_id=clinic.id,
        user_id=int(user_id),
        sender='clinic',
        text=None,
        attachment_url=relative_url,
        attachment_type=upload_type,
        created_at=datetime.utcnow()
    )
    db.session.add(msg)
    db.session.commit()

    payload = msg.to_dict()
    try:
        room = f"chat_{clinic.id}_{user_id}"
        user_room = f"user_{user_id}"
        socketio.emit('chat_message', {'clinic_id': clinic.id, 'user_id': int(user_id), 'message': payload}, room=room)
        socketio.emit('unread_update', {'clinic_id': clinic.id, 'user_id': int(user_id), 'last_message': payload}, room=user_room)
    except Exception:
        pass

    return jsonify({'ok': True, 'message': payload})


@chat_bp.route('/send', methods=['POST'])
@login_required
def send_message():
    clinic_id = request.form.get('clinic_id') or request.json.get('clinic_id')
    text = request.form.get('text') or request.json.get('text')
    if not clinic_id or not text:
        return jsonify({'error': 'clinic_id and text required'}), 400
    clinic = Clinic.query.get(clinic_id)
    if not clinic:
        return jsonify({'error': 'clinic not found'}), 404
    msg = ClinicMessage(
        clinic_id=clinic.id,
        user_id=current_user.id,
        sender='user',
        text=text,
        created_at=datetime.utcnow()
    )
    db.session.add(msg)
    db.session.commit()
    payload = msg.to_dict()
    try:
        room = f"chat_{clinic.id}_{current_user.id}"
        clinic_room = f"clinic_{clinic.id}"
        socketio.emit('chat_message', {'clinic_id': clinic.id, 'user_id': current_user.id, 'message': payload}, room=room)
        socketio.emit('unread_update', {'clinic_id': clinic.id, 'user_id': current_user.id, 'last_message': payload}, room=clinic_room)
    except Exception:
        pass
    return jsonify({'ok': True, 'message': payload})


@chat_bp.route('/history/<int:clinic_id>')
def history(clinic_id):
    clinic = Clinic.query.get_or_404(clinic_id)
    clinic_account_id = session.get('clinic_account_id')
    user_id = request.args.get('user_id', type=int)

    # 1. If user_id is explicitly provided in query params
    if user_id:
        if clinic_account_id:
            c_acc = Clinic.query.filter_by(clinic_account_id=clinic_account_id).first()
            if c_acc and c_acc.id == clinic.id:
                unread = ClinicMessage.query.filter_by(clinic_id=clinic.id, user_id=user_id, sender='user', is_read=False).all()
                for m in unread:
                    m.is_read = True
                if unread:
                    db.session.commit()
                msgs = ClinicMessage.query.filter_by(clinic_id=clinic.id, user_id=user_id)\
                    .order_by(ClinicMessage.created_at.asc()).all()
                return jsonify([m.to_dict() for m in msgs])

        if current_user.is_authenticated and current_user.id == user_id:
            msgs = ClinicMessage.query.filter_by(clinic_id=clinic.id, user_id=user_id)\
                .order_by(ClinicMessage.created_at.asc()).all()
            return jsonify([m.to_dict() for m in msgs])

    # 2. If user_id is not provided, check if current parent user is logged in
    if current_user.is_authenticated:
        msgs = ClinicMessage.query.filter_by(clinic_id=clinic.id, user_id=current_user.id)\
            .order_by(ClinicMessage.created_at.asc()).all()
        return jsonify([m.to_dict() for m in msgs])

    # 3. Default fallback for guests or missing parameters: return empty message list cleanly (200 OK)
    return jsonify([])




@chat_bp.route('/inbox')
def clinic_inbox():
    clinic_account_id = session.get('clinic_account_id')
    if not clinic_account_id:
        flash('Clinic login required to view inbox.', 'warning')
        return redirect(url_for('clinic_portal.login'))
    clinic = Clinic.query.filter_by(clinic_account_id=clinic_account_id).first()
    if not clinic:
        flash('No clinic found for this account.', 'warning')
        return redirect(url_for('clinic_portal.dashboard'))
    from sqlalchemy import func
    threads = db.session.query(ClinicMessage.user_id, func.max(ClinicMessage.created_at).label('last'))\
        .filter(ClinicMessage.clinic_id == clinic.id)\
        .group_by(ClinicMessage.user_id)\
        .order_by(func.max(ClinicMessage.created_at).desc()).all()
    users = []
    for uid, last in threads:
        user = User.query.get(uid)
        last_msg = ClinicMessage.query.filter_by(clinic_id=clinic.id, user_id=uid).order_by(ClinicMessage.created_at.desc()).first()
        unread_count = ClinicMessage.query.filter_by(clinic_id=clinic.id, user_id=uid, sender='user', is_read=False).count()
        children_data = [{
            'name': c.name,
            'age_display': c.age_display,
            'profile_color': c.profile_color
        } for c in user.children]
        
        users.append({
            'user': {
                'id': user.id, 
                'name': f'{user.first_name} {user.last_name}', 
                'email': user.email,
                'phone': user.phone,
                'children': children_data
            }, 
            'last': last_msg.to_dict() if last_msg else None, 
            'unread_count': unread_count
        })
    account = ClinicAccount.query.get(clinic_account_id)
    return render_template('clinic_portal/inbox.html', account=account, clinic=clinic, threads=users)


@chat_bp.route('/reply', methods=['POST'])
def clinic_reply():
    clinic_account_id = session.get('clinic_account_id')
    if not clinic_account_id:
        return jsonify({'error': 'clinic login required'}), 403
    clinic = Clinic.query.filter_by(clinic_account_id=clinic_account_id).first()
    if not clinic:
        return jsonify({'error': 'clinic not found'}), 404
    user_id = request.form.get('user_id') or request.json.get('user_id')
    text = request.form.get('text') or request.json.get('text')
    if not user_id or not text:
        return jsonify({'error': 'user_id and text required'}), 400
    msg = ClinicMessage(clinic_id=clinic.id, user_id=user_id, sender='clinic', text=text)
    db.session.add(msg)
    db.session.commit()
    payload = msg.to_dict()
    try:
        room = f"chat_{clinic.id}_{user_id}"
        user_room = f"user_{user_id}"
        socketio.emit('chat_message', {'clinic_id': clinic.id, 'user_id': int(user_id), 'message': payload}, room=room)
        socketio.emit('unread_update', {'clinic_id': clinic.id, 'user_id': int(user_id), 'last_message': payload}, room=user_room)
    except Exception:
        pass
    return jsonify({'ok': True, 'message': payload})


# ---------------------------------------------------------------------------
# WebSocket Event Handlers Registration
# ---------------------------------------------------------------------------

def register_socket_events(sio):
    from flask_socketio import emit, join_room, leave_room

    @sio.on('join')
    def handle_join(data):
        try:
            cid = data.get('clinic_id')
            uid = data.get('user_id')
            if cid and uid:
                chat_room = f"chat_{cid}_{uid}"
                clinic_room = f"clinic_{cid}"
                user_room = f"user_{uid}"
                join_room(chat_room)
                join_room(clinic_room)
                join_room(user_room)
                emit('room_joined', {'room': chat_room, 'ok': True})
        except Exception as e:
            print("Socket join error:", e)

    @sio.on('send_message')
    def handle_send_message(data):
        try:
            cid = data.get('clinic_id')
            uid = data.get('user_id') or (current_user.id if current_user.is_authenticated else None)
            text = (data.get('text') or '').strip()
            if not cid or not uid or not text:
                emit('error', {'message': 'clinic_id, user_id, and text required'})
                return
            
            msg = ClinicMessage(
                clinic_id=int(cid),
                user_id=int(uid),
                sender='user',
                text=text,
                created_at=datetime.utcnow()
            )
            db.session.add(msg)
            db.session.commit()
            
            payload = msg.to_dict()
            room = f"chat_{cid}_{uid}"
            clinic_room = f"clinic_{cid}"
            
            sio.emit('chat_message', {'clinic_id': int(cid), 'user_id': int(uid), 'message': payload}, room=room)
            sio.emit('unread_update', {
                'clinic_id': int(cid),
                'user_id': int(uid),
                'last_message': payload
            }, room=clinic_room)
        except Exception as e:
            print("Socket send_message error:", e)
            emit('error', {'message': str(e)})

    @sio.on('clinic_reply')
    def handle_clinic_reply(data):
        try:
            cid = data.get('clinic_id')
            uid = data.get('user_id')
            text = (data.get('text') or '').strip()
            if not cid or not uid or not text:
                emit('error', {'message': 'clinic_id, user_id, and text required'})
                return
            
            msg = ClinicMessage(
                clinic_id=int(cid),
                user_id=int(uid),
                sender='clinic',
                text=text,
                created_at=datetime.utcnow()
            )
            db.session.add(msg)
            db.session.commit()
            
            payload = msg.to_dict()
            room = f"chat_{cid}_{uid}"
            user_room = f"user_{uid}"
            
            sio.emit('chat_message', {'clinic_id': int(cid), 'user_id': int(uid), 'message': payload}, room=room)
            sio.emit('unread_update', {
                'clinic_id': int(cid),
                'user_id': int(uid),
                'last_message': payload
            }, room=user_room)
        except Exception as e:
            print("Socket clinic_reply error:", e)
            emit('error', {'message': str(e)})

    @sio.on('typing')
    def handle_typing(data):
        try:
            cid = data.get('clinic_id')
            uid = data.get('user_id')
            sender = data.get('sender', 'user')
            is_typing = data.get('is_typing', True)
            if cid and uid:
                room = f"chat_{cid}_{uid}"
                sio.emit('typing_status', {
                    'clinic_id': int(cid),
                    'user_id': int(uid),
                    'sender': sender,
                    'is_typing': bool(is_typing)
                }, room=room, include_self=False)
        except Exception:
            pass

    @sio.on('mark_read')
    def handle_mark_read(data):
        try:
            cid = data.get('clinic_id')
            uid = data.get('user_id')
            reader = data.get('reader')
            if cid and uid:
                if reader == 'clinic':
                    unread = ClinicMessage.query.filter_by(clinic_id=cid, user_id=uid, sender='user', is_read=False).all()
                else:
                    unread = ClinicMessage.query.filter_by(clinic_id=cid, user_id=uid, sender='clinic', is_read=False).all()
                for m in unread:
                    m.is_read = True
                if unread:
                    db.session.commit()
                room = f"chat_{cid}_{uid}"
                sio.emit('messages_read', {'clinic_id': int(cid), 'user_id': int(uid), 'reader': reader}, room=room)
        except Exception:
            pass

    @sio.on('bot_query')
    def handle_bot_query(data):
        try:
            text = (data.get('text') or '').strip()
            if not text:
                return
            response = _build_bot_response(text)
            emit('bot_response', {
                **response,
                'sender': 'assistant',
                'created_at': datetime.utcnow().isoformat()
            })
        except Exception as e:
            print("Socket bot_query error:", e)


# ---------------------------------------------------------------------------
# PaPrep Assistant Automated Chatbot Engine
# ---------------------------------------------------------------------------

_CHATBOT_CHILDCARE_TERMS = {
    'baby', 'babies', 'infant', 'infants', 'newborn', 'newborns', 'child',
    'children', 'kid', 'kids', 'toddler', 'toddlers', 'parent', 'parenting',
    'breastfeeding', 'breastfeed', 'feeding', 'feed', 'solid', 'food',
    'nutrition', 'milk', 'formula', 'sleep', 'crying', 'diaper', 'fever',
    'cough', 'cold', 'diarrhea', 'vomiting', 'rash', 'vaccine', 'vaccination',
    'immunization', 'development', 'safety', 'teething', 'sanggol', 'bata',
    'pagkain', 'pagpapasuso', 'pagpapakain', 'lagnat', 'ubo', 'pagtatae',
    'pagsusuka', 'tulog', 'iyak', 'bakuna', 'kaligtasan', 'pag-unlad',
}
_CHATBOT_TAGALOG_TERMS = {
    'ano', 'paano', 'kailan', 'bakit', 'sanggol', 'bata', 'pagkain',
    'pagpapasuso', 'pagpapakain', 'lagnat', 'ubo', 'pagtatae', 'pagsusuka',
    'tulog', 'iyak', 'bakuna', 'kaligtasan', 'buwan', 'huwag', 'simulan',
    'magsimula', 'pag-unlad',
}
_CHATBOT_NAVIGATION_PHRASES = (
    'open ', 'go to ', 'where is ', 'where can i ', 'where can i find ',
    'find ', 'take me to ', 'show me ', 'help me use ', 'help me find ',
    'help me with ', 'how do i access ', 'how do i use ', 'how do i get to ', 'how to find ',
    'navigate to ', 'visit ', 'contact ',
)


def _is_childcare_question(text):
    words = set(re.findall(r'[^\W_]+', (text or '').casefold(), flags=re.UNICODE))
    words = {_CHATBOT_TERM_ALIASES.get(word, word) for word in words}
    return bool(words & _CHATBOT_CHILDCARE_TERMS)


def _is_tagalog_question(text):
    words = set(re.findall(r'[^\W_]+', (text or '').casefold(), flags=re.UNICODE))
    return bool(words & _CHATBOT_TAGALOG_TERMS)


def _chatbot_navigation_shortcuts():
    return [
        {'label': 'Open symptom checklist', 'url': url_for('symptoms.fever_tracker'), 'icon': 'bi-clipboard2-pulse'},
        {'label': 'Contact clinic', 'url': url_for('clinics.clinic_locator'), 'icon': 'bi-hospital'},
    ]


def _chatbot_source_shortcuts(sources):
    shortcuts = []
    seen = set()
    for source in sources:
        module_id = source['module_id']
        if module_id in seen:
            continue
        seen.add(module_id)
        shortcuts.append({
            'label': f"Open {source['module_title']}",
            'url': url_for('modules.given_module_viewer', given_id=module_id),
            'icon': 'bi-book',
        })
    return shortcuts + _chatbot_navigation_shortcuts()


def _build_bot_response(text):
    emergency_reply = _chatbot_emergency_reply(text)
    if emergency_reply:
        return {
            'ok': True,
            'text': emergency_reply,
            'shortcuts': _chatbot_navigation_shortcuts(),
            'actions': [],
        }

    normalized = ' '.join((text or '').casefold().split())
    direct_feature_names = {
        'common ailments tracker',
        'fever tracker',
        'temperature log',
        'clinic finder',
        'clinic locator',
        'learning modules',
    }
    if normalized in direct_feature_names or any(
        normalized.startswith(phrase) for phrase in _CHATBOT_NAVIGATION_PHRASES
    ):
        feature_result = match_feature_request(text)
        if feature_result['match']:
            feature_id = feature_result['match']
            feature = FEATURE_REGISTRY[feature_id]
            return {
                'ok': True,
                'text': f"I can help you find **{feature['name']}**. Use the button below to open it.",
                'shortcuts': [{
                    'label': feature['name'],
                    'url': f"{feature['url']}?help={feature_id}",
                    'icon': 'bi-arrow-right-circle',
                }],
                'actions': [],
            }
        if feature_result['matches']:
            return {
                'ok': True,
                'text': 'Which PaPrep feature are you looking for?',
                'shortcuts': [{
                    'label': FEATURE_REGISTRY[feature_id]['name'],
                    'url': f"{FEATURE_REGISTRY[feature_id]['url']}?help={feature_id}",
                    'icon': 'bi-arrow-right-circle',
                } for feature_id in feature_result['matches']],
                'actions': [],
            }
        return {
            'ok': True,
            'text': 'I can help you find these PaPrep features:',
            'shortcuts': [{
                'label': feature['name'],
                'url': f"{feature['url']}?help={feature_id}",
                'icon': 'bi-arrow-right-circle',
            } for feature_id, feature in FEATURE_REGISTRY.items()],
            'actions': [],
        }

    greeting = normalized.strip(' .,!?~:;')
    if greeting in {'hi', 'hello', 'hey', 'kamusta', 'kumusta', 'mabuhay'}:
        return {
            'ok': True,
            'text': 'Hello! I can help first-time parents with childcare questions using PaPrep modules, or help you find a PaPrep feature.',
            'shortcuts': _chatbot_navigation_shortcuts(),
            'actions': ['How do I start solid foods?', 'Find a clinic'],
        }

    if not _is_childcare_question(text):
        return {
            'ok': True,
            'text': "I'm a childcare helper for first-time parents, so I can't help with that topic. I can answer childcare questions from PaPrep modules or help you find a PaPrep feature.",
            'shortcuts': [],
            'actions': ['Find a clinic', 'Open symptom checklist'],
        }

    modules, is_test_content = _chatbot_module_policy()
    if not modules:
        return {
            'ok': True,
            'text': "I can't answer this from a PaPrep module approved for the helper yet. No module is currently approved, so I won't use general knowledge. You can still open the symptom checklist or contact a clinic.",
            'shortcuts': _chatbot_navigation_shortcuts(),
            'actions': [],
        }

    sources = _retrieve_chatbot_sources(text, modules)
    if not sources:
        return {
            'ok': True,
            'text': "I couldn't find this topic in the currently available PaPrep modules, so I won't answer from general knowledge. You can open the symptom checklist or contact a clinic.",
            'shortcuts': _chatbot_navigation_shortcuts(),
            'actions': [],
        }

    source_titles = list(dict.fromkeys(source['slide_title'] for source in sources))
    source_context = '\n\n'.join(
        f"Module: {source['module_title']}\nSlide {source['slide_number']}: {source['slide_title']}\n{source['text']}"
        for source in sources
    )
    language = 'Tagalog' if _is_tagalog_question(text) else 'English'
    system_prompt = (
        'You are PaPrep Childcare Helper for first-time parents. Answer only from the provided '
        'PaPrep module excerpts. Do not use outside knowledge, add unsupported advice, diagnose, '
        'or invent facts. If the excerpts do not answer the topic, say that the PaPrep module does '
        'not cover it. Keep the answer concise and practical. Write in ' + language + '. '
        'Do not ask for or repeat names, medical records, or identifying details.'
    )
    prompt = (
        f"{system_prompt}\n\nThe parent needs help with this module topic: {'; '.join(source_titles)}.\n\n"
        f"Use only these source excerpts:\n{source_context}"
    )
    gemini_key = current_app.config.get('GEMINI_API_KEY')
    gemini_model = current_app.config.get('GEMINI_MODEL', 'gemini-3.6-flash')
    shortcuts = _chatbot_source_shortcuts(sources)
    if not gemini_key:
        current_app.logger.error('Chatbot answer generation unavailable: GEMINI_API_KEY is not configured')
        return {
            'ok': False,
            'text': 'I found a matching PaPrep module but could not generate a grounded answer because Gemini is unavailable. Open the cited module or contact a clinic.',
            'shortcuts': shortcuts,
            'actions': [],
            'http_status': 503,
        }

    try:
        import google.generativeai as genai
        genai.configure(api_key=gemini_key)
        model = genai.GenerativeModel(gemini_model)
        response = model.generate_content(prompt)
        reply = getattr(response, 'text', None)
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError('Gemini returned no answer text')
        current_app.logger.info(
            'Generated grounded childcare response (model=%s, source_count=%s)',
            gemini_model,
            len(sources),
        )
    except Exception:
        current_app.logger.exception('Grounded childcare response failed (model=%s)', gemini_model)
        return {
            'ok': False,
            'text': 'I found a matching PaPrep module but could not generate a grounded answer right now. Open the cited module or contact a clinic.',
            'shortcuts': shortcuts,
            'actions': [],
            'http_status': 503,
        }

    citations = '; '.join(
        f"{source['module_title']} (slide {source['slide_number']})"
        for source in sources
    )
    reply += f"\n\n**Source:** {citations}."
    if is_test_content:
        reply += '\n\n**Pending pediatrician review - local test content only.**'
    return {
        'ok': True,
        'text': reply,
        'shortcuts': shortcuts,
        'actions': [],
    }


def match_bot_intent(text):
    """Keep the existing three-value response contract for older callers."""
    response = _build_bot_response(text)
    return response['text'], response['shortcuts'], response['actions']


@chat_bp.route('/bot', methods=['POST'])
@login_required
def bot_reply():
    data = request.get_json(silent=True) or {}
    text = (data.get('text') or '').strip()
    if not text:
        return jsonify({'error': 'Message text is required'}), 400

    response = _build_bot_response(text)
    http_status = response.pop('http_status', 200)
    response.update({
        'sender': 'assistant',
        'auto_redirect': response['text'].startswith('I can help you find **'),
        'created_at': datetime.utcnow().isoformat()
    })
    return jsonify(response), http_status
