"""
Dynamic column mapper — detects and maps arbitrary Excel/CSV columns
to the internal field names the parser expects.
"""
import difflib

# Internal field → display label + required flag
FIELDS = {
    'student_name':        {'label': 'Student Name',        'required': True},
    'class_name':          {'label': 'Class / Grade',        'required': True},
    'roll_number':         {'label': 'Roll Number',          'required': True},
    'parent_phone':        {'label': 'Parent Phone',         'required': True},
    'total_amount':        {'label': 'Total Amount (Rs.)',   'required': True},
    'due_date':            {'label': 'Due Date',             'required': True},
    'tuition_fee':         {'label': 'Tuition Fee',          'required': False},
    'transport_fee':       {'label': 'Transport / Van Fee',  'required': False},
    'other_fees':          {'label': 'Other / Misc Fees',    'required': False},
    'outstanding_balance': {'label': 'Outstanding Balance',  'required': False},
}

# Known aliases for each field (lowercase, spaces or underscores)
_ALIASES = {
    'student_name': [
        'student name', 'name', 'student', 'pupil name', 'child name',
        'full name', 'sname', 'student_name', 'talb naam', 'طالب علم',
    ],
    'class_name': [
        'class', 'class name', 'grade', 'section', 'std', 'standard',
        'form', 'class_name', 'classname', 'جماعت', 'درجہ',
    ],
    'roll_number': [
        'roll number', 'roll no', 'roll', 'rollno', 'reg no', 'registration',
        'admission no', 'admission number', 'id', 'student id', 'roll_number',
        'roll_no', 'gr no', 'رول نمبر',
    ],
    'parent_phone': [
        'parent phone', 'phone', 'mobile', 'contact', 'phone no', 'mobile no',
        'whatsapp', 'cell', 'contact no', 'father phone', 'guardian phone',
        'parent_phone', 'phone_number', 'mob', 'cell no', 'والدین فون',
    ],
    'total_amount': [
        'total amount', 'total', 'amount', 'fee', 'fees', 'total fee',
        'net fee', 'total fees', 'total_amount', 'totalfee', 'رقم', 'کل رقم',
        'payable', 'net payable',
    ],
    'due_date': [
        'due date', 'date', 'payment date', 'deadline', 'last date',
        'due_date', 'duedate', 'تاریخ', 'last payment date',
    ],
    'tuition_fee': [
        'tuition fee', 'tuition', 'monthly fee', 'school fee', 'tuition_fee',
        'tution fee', 'tution',
    ],
    'transport_fee': [
        'transport fee', 'transport', 'van fee', 'bus fee', 'van',
        'transport_fee', 'van charges',
    ],
    'other_fees': [
        'other fees', 'other', 'misc', 'miscellaneous', 'extra fees',
        'other_fees', 'additional fees', 'activity fee',
    ],
    'outstanding_balance': [
        'outstanding balance', 'outstanding', 'balance', 'remaining',
        'arrears', 'due amount', 'outstanding_balance', 'prev balance',
        'previous balance', 'carry forward',
    ],
}

# Map internal field → standard column name used by FileParser
FIELD_TO_STD_COL = {
    'student_name':        'Student Name',
    'class_name':          'Class',
    'roll_number':         'Roll Number',
    'parent_phone':        'Parent Phone',
    'total_amount':        'Total Amount',
    'due_date':            'Due Date',
    'tuition_fee':         'Tuition Fee',
    'transport_fee':       'Transport Fee',
    'other_fees':          'Other Fees',
    'outstanding_balance': 'Outstanding Balance',
}


def _score(col_lower: str, aliases: list) -> float:
    """Best similarity score between col and any alias."""
    if col_lower in aliases:
        return 1.0
    return max(
        (difflib.SequenceMatcher(None, col_lower, a).ratio() for a in aliases),
        default=0.0,
    )


def auto_detect(file_columns: list) -> dict:
    """
    Auto-detect {internal_field: file_column_or_None} from the file's headers.
    Uses exact match first, then fuzzy matching (threshold 0.60).
    """
    mapping   = {f: None for f in FIELDS}
    used_cols = set()

    for field, aliases in _ALIASES.items():
        best_col, best_score = None, 0.0

        for col in file_columns:
            if col in used_cols:
                continue
            s = _score(col.lower().strip(), aliases)
            if s > best_score:
                best_score, best_col = s, col

        if best_score >= 0.60:
            mapping[field] = best_col
            used_cols.add(best_col)

    return mapping


def apply_mapping(df, column_mapping: dict):
    """
    Rename df columns according to mapping so FileParser can read them.
    column_mapping: {internal_field: original_file_column}
    Returns renamed DataFrame.
    """
    rename = {}
    for field, file_col in column_mapping.items():
        if file_col and file_col in df.columns:
            std = FIELD_TO_STD_COL.get(field)
            if std:
                rename[file_col] = std
    return df.rename(columns=rename)
