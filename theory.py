from secrets import SystemRandom, token_hex
from sqlalchemy import select, func
from fastapi import HTTPException
from models import TheoryQuestion, TheoryAttempt, TheoryAttemptAnswer, QuizTicket, ExamStandard
from bank import CATEGORIES
from ml_predictor import theory_probability

def question_dict(question):
    return {column.name: getattr(question, column.name) for column in question.__table__.columns}

def progress(db, student_id):
    scores = list(db.scalars(select(TheoryAttempt.score_percent).where(TheoryAttempt.student_id == student_id).order_by(TheoryAttempt.id)))
    categories = {key: dict(total=0, mistakes=0, accuracy=None) for key in CATEGORIES}
    query = select(TheoryAttemptAnswer.category, TheoryAttemptAnswer.is_correct, func.count()).join(TheoryAttempt).where(TheoryAttempt.student_id == student_id).group_by(TheoryAttemptAnswer.category, TheoryAttemptAnswer.is_correct)
    for category, correct, count in db.execute(query):
        categories[category]['total'] += count
        if not correct:
            categories[category]['mistakes'] += count
    for row in categories.values():
        if row['total']:
            row['accuracy'] = round(100 * (1 - row['mistakes'] / row['total']), 1)
    worst = max(categories, key=lambda key: categories[key]['mistakes'])
    threshold = db.get(ExamStandard, 1).pass_percent
    return dict(attempts=len(scores), average=sum(scores)/len(scores) if scores else None, weakest_category=worst if categories[worst]['mistakes'] else None, categories=categories, probability=theory_probability(scores, [x['accuracy'] for x in categories.values() if x['total']], threshold))

def start(db, student_id):
    standard = db.get(ExamStandard, 1)
    pool = list(db.scalars(select(TheoryQuestion).where(TheoryQuestion.is_active.is_(True))))
    if len(pool) < standard.quiz_count:
        raise HTTPException(409, 'Too few active questions for the configured test length')
    questions = [question_dict(q) for q in SystemRandom().sample(pool, standard.quiz_count)]
    ticket = QuizTicket(student_id=student_id, questions=questions, token=token_hex(24), pass_percent=standard.pass_percent)
    db.merge(ticket)
    db.commit()
    return dict(token=ticket.token, questions=[{k:v for k,v in q.items() if k not in ('correct_option','explanation')} for q in questions])

def submit(db, student_id, token, answers):
    ticket = db.get(QuizTicket, student_id)
    if not ticket or ticket.token != token:
        raise HTTPException(409, 'This test has ended or was replaced')
    if set(answers) != {q['id'] for q in ticket.questions}:
        raise HTTPException(422, 'Answer every assigned question exactly once')
    result = record_attempt(db, student_id, ticket.questions, answers)
    result['passed'] = result['percent'] >= ticket.pass_percent
    db.delete(ticket)
    db.commit()
    return result


def record_attempt(db, student_id, questions, answers, created_at=None):
    """Grade and persist one set of answers within the caller's transaction."""
    count = len(answers)
    correct = sum(answers[q['id']] == q['correct_option'] for q in questions)
    score = 100 * correct / count
    attempt = TheoryAttempt(student_id=student_id, total_questions=count, correct_count=correct, score_percent=score, predicted_pass_prob=0)
    if created_at is not None:
        attempt.created_at = created_at
    db.add(attempt)
    db.flush()
    review = []
    for question in questions:
        choice = answers[question['id']]
        right = choice == question['correct_option']
        exists = db.get(TheoryQuestion, question['id'])
        db.add(TheoryAttemptAnswer(attempt_id=attempt.id, question_id=exists.id if exists else None, category=question['category'], selected_option=choice, is_correct=right))
        if not right:
            review.append(dict(question=question['question_text'], selected=question['option_'+choice.lower()], correct=question['option_'+question['correct_option'].lower()], explanation=question['explanation']))
    result = progress(db, student_id)
    attempt.predicted_pass_prob = result['probability']
    attempt.weakest_category = result['weakest_category']
    return dict(correct=correct, total=count, percent=score, predicted_pass_prob=attempt.predicted_pass_prob,
                review=review, progress=result)
