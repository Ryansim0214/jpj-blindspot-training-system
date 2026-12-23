"""Original practice questions for Malaysian learners. Each group has six items."""
from random import Random
from models import TheoryQuestion

CATEGORIES = ['Road Signs & Markings (Papan Tanda)', 'Traffic Rules & Right of Way (Peraturan Jalan Raya)', 'KEJARA Demerit System', 'Blind-Spot & Defensive Driving (Keselamatan & Titik Buta)']
# Stem | correct answer | three distractors | teaching note
BANK = [
'''What must you do at a BERHENTI sign?|Stop at the stop line|Sound the horn|Accelerate through|Only stop at night|Stop fully and proceed when the way is safe.
What does BERI LALUAN mean?|Give way|No parking|School zone|Road closed|Yield to traffic with priority before entering.
A yellow box junction is ahead. When should you enter?|When your exit is clear|Whenever the light is green|When the driver behind honks|To wait in the middle|Keeping the box clear prevents blocking cross traffic.
What does a zebra crossing mark?|A pedestrian crossing|A parking bay|A bus lane|A motorcycle lane|Look for pedestrians and allow them to cross safely.
What does a circular red sign with a horizontal white bar mean?|No entry|Stop briefly|Two-way road|End of restriction|Vehicles must not enter from that direction.
What does a bend warning sign tell you to do?|Slow down before the bend|Overtake on the bend|Brake sharply mid-bend|Move onto the shoulder|Adjust speed before steering into the curve.''',
'''Which side of a two-way Malaysian road should you normally drive on?|Left|Right|Either side|Middle|Malaysia uses left-hand traffic.
At a roundabout without contrary signs or signals, whom do you give way to?|Traffic approaching from your right in the roundabout|Only buses|Traffic waiting behind you|No one|Check circulating traffic before entering.
What should you do when a traffic light turns amber?|Stop if you can do so safely|Speed up|Reverse|Always brake abruptly|Amber signals that the lights are changing.
An ambulance approaches with siren and lights. What should you do?|Give way safely|Follow it closely|Stop inside a junction|Race it|Make space without creating another hazard.
Before turning across oncoming traffic you should do what?|Wait for a safe gap|Rely on your signal for priority|Force others to brake|Close your eyes briefly|Signalling communicates intent but does not grant priority.
When should the driver fasten their seat belt?|Before moving off|Only on expressways|Only above 60 km/h|After the first junction|Restraints protect occupants from the beginning of the journey.''',
'''What is the main purpose of KEJARA?|Discourage repeated scheduled traffic offences|Issue insurance policies|Collect toll fees|Register vehicles|Demerit points support driver accountability.
What does a KEJARA demerit point represent?|A penalty associated with a scheduled offence|A driving reward|An insurance discount|A licence upgrade|Scheduled traffic offences can attract demerit points.
Which agency administers driver licensing and KEJARA in Malaysia?|JPJ|The Fire Department|The local library|A toll operator|Jabatan Pengangkutan Jalan administers driver licensing.
Which behaviour can attract KEJARA points?|Disobeying a red traffic light|Wearing a seat belt|Checking mirrors|Stopping at a stop sign|Running a red light is a scheduled traffic offence.
What can repeated scheduled offences put at risk?|Your entitlement to drive|Your vehicle colour|Your number plate font|Your fuel grade|Accumulating points can lead to licensing action.
Where should you verify your current demerit record?|Through an official JPJ channel|An anonymous social post|A petrol station receipt|A passenger estimate|Use official records for licensing decisions.''',
'''Which check covers an area your mirrors may miss?|A brief shoulder check|Looking only ahead|Checking the speedometer|Sounding the horn|A shoulder check helps reveal adjacent road users.
A motorcycle disappears from your side mirror before a lane change. What should you do?|Delay moving and check the blind spot|Move immediately|Increase radio volume|Brake hard without checking|It may still be beside your vehicle.
Why leave a larger following distance in rain?|Braking distance can increase|Tyres gain grip|Visibility always improves|Speed limits increase|Wet surfaces reduce available grip.
How should you position yourself near a large lorry?|Avoid lingering in its blind spots|Stay beside its cab|Follow its bumper|Pass on a bend|Large vehicles have extensive areas of limited visibility.
What should you do before opening a roadside door?|Check mirrors and look for cyclists and motorcycles|Open it quickly|Sound the horn only|Wait for a passenger to check|Opening a door into traffic can cause a collision.
What is a defensive response to a tailgating vehicle?|Increase the gap ahead and let it pass safely|Brake to frighten the driver|Race it|Block overtaking|Extra space ahead reduces the need for sudden braking.''']
def seed_bank(db):
    rng = Random(17)
    for category, group in zip(CATEGORIES, BANK):
        for row in group.splitlines():
            stem, correct, *rest = row.split('|')
            options = [correct, *rest[:3]]
            rng.shuffle(options)
            db.add(TheoryQuestion(category=category, question_text=stem, correct_option='ABCD'[options.index(correct)], explanation=rest[3], difficulty='easy', **dict(zip(('option_a','option_b','option_c','option_d'), options))))
