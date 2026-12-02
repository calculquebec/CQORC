#!/bin/env python3
import os, argparse
from common import check_cqorc_interfaces_version

check_cqorc_interfaces_version()

import cqorc_interfaces.google.GCalInterface as GCalInterface
import CQORCcalendar

from common import valid_date, to_iso8061, ISO_8061_FORMAT, get_config, get_title
from common import get_trainer_keys
from common import Trainers
from collections import Counter
from datetime import datetime, timedelta

parser = argparse.ArgumentParser()
parser.add_argument("--date", metavar=ISO_8061_FORMAT, type=valid_date, help="Generate for the first event on this date")
parser.add_argument("--course_id", help="Generate events for the course specified by the course_id")
parser.add_argument("--config_dir", default=".", help="Directory that holds the configuration files")
parser.add_argument("--secrets_dir", default="./secrets", help="Directory that holds the configuration files")
parser.add_argument("--all", default=False, action='store_true', help="Act for all events")
parser.add_argument("--create", default=False, action='store_true', help="Create events")
parser.add_argument("--update", default=False, action='store_true', help="Update events")
parser.add_argument("--delete", default=False, action='store_true', help="Delete events")
parser.add_argument("--course", default=False, action='store_true', help="Course event")
parser.add_argument("--post_mortem", default=False, action='store_true', help="Post_mortem event")
parser.add_argument("--présentiel", "--presentiel", dest="presentiel", action='store_true', help="Create or update an in-person course event without a Zoom invitation")
parser.add_argument("--no-notifications", default=False, action='store_true', help="Do not send update notifications to attendees")
parser.add_argument("--dry-run", default=False, action='store_true', help="Dry-run")
args = parser.parse_args()

# read configuration files
config = get_config(args)
trainers = Trainers(config['global']['trainers_db'])

secrets_dir = os.environ.get('CQORC_SECRETS_DIR', args.secrets_dir)
credentials_file = config['google']['credentials_file']
credentials_file_path = os.path.join(secrets_dir, credentials_file)
timezone = config['google.calendar'].get('timezone', config['global']['timezone'])
gcal = GCalInterface.GCalInterface(credentials_file_path, config['google.calendar']['calendar_id'], timezone)

start_offset_minutes = int(config['google.calendar']['start_offset_minutes'])

# get the events from the working calendar in the Google spreadsheets
calendar = CQORCcalendar.Calendar(config, args)
sessions = calendar.get_all_sessions()

# list courses on multiple sessions.
counter = Counter(item["course_id"] for item in sessions)

# Identify course_ids that appear more than once
duplicate_ids = {course_id for course_id, count in counter.items() if count > 1}

# Select the session with the latest end_date for each duplicate course_id for the given course_id
latest_sessions_duplicate_course = {}
for item in sessions:
    course_id = item["course_id"]
    if course_id in duplicate_ids:
        current_end = to_iso8061(item["end_date"])
        if course_id not in latest_sessions_duplicate_course or current_end > to_iso8061(latest_sessions_duplicate_course[course_id]["end_date"]):
            latest_sessions_duplicate_course[course_id] = item
latest_session = list(latest_sessions_duplicate_course.values())
latest_session = [session for session in latest_session if args.course_id == session['course_id']]

# keep only sessions on the date listed
if args.date:
    sessions = [session for session in sessions if args.date.date().isoformat() in session['start_date']]
# keep only sessions for the given course_id
if args.course_id:
    sessions = [session for session in sessions if args.course_id == session['course_id']]

if args.no_notifications:
    send_updates = "none"
else:
    send_updates = "all"

for session in sessions:
    try:
        attendees = [trainers.calendar_email(key) for key in get_trainer_keys(session, ['instructor', 'host', 'assistants'])]
        google_meet_link = config['google.calendar']['google_meet_link']
        post_mortem_doc_link = config['slack']['post_mortem_link']
        if args.presentiel:
            course_description = "Événement en présentiel."
            if session['site']:
                course_description += f" Lieu : {session['site']}."
        else:
            course_description = "Voyez l'invitation envoyée par Zoom, ou encore le canal sur Slack pour les liens"
        event_dict = {
            "course": {
                "title": f"{get_title(session)}",
                "start_time": to_iso8061(session['start_date']) + timedelta(minutes=start_offset_minutes),
                "end_time": to_iso8061(session['end_date']),
                "description": course_description,
                "session_id": 'private_gcal_id'
            },
            "post_mortem": {
                "title": f"{get_title(session)} - post mortem",
                "start_time": to_iso8061(session['end_date']),
                "end_time":  to_iso8061(session['end_date']) + timedelta(minutes=30),
                "description": f"""Voici le lien Google Meet <a href="{google_meet_link}">{google_meet_link}</a> et le Google doc post-mortem <a href="{post_mortem_doc_link}">{post_mortem_doc_link}</a>. Le google doc post-mortem se retrouve aussi sur le canal Slack""",
                "session_id": 'post_mortem_private_gcal_id'
            }
        }
        event_list = []
        if args.course:
            event_list.append(event_dict['course'])
        if args.post_mortem:
            event_list.append(event_dict['post_mortem'])

        if args.create:
            if not latest_session:
                latest_session = [session]
            for event_type in event_list:
                if event_type['session_id'] == 'private_gcal_id' or (event_type['session_id'] == 'post_mortem_private_gcal_id' and event_type['start_time'] == to_iso8061(latest_session[0]['end_date'])):
                    if session[event_type['session_id']]:
                        event_id = session[event_type['session_id']]
                        print(f"Calendar ID found: {session[event_type['session_id']]}, not creating a new event")
                    elif args.dry_run:
                        cmd = f"gcal.create_event({event_type['start_time'].isoformat()}, {event_type['end_time'].isoformat()}, {event_type['title']}, {event_type['description']}, {attendees}, send_updates={send_updates})"
                        print(f"Dry-run: would run {cmd}")
                    else:
                        event = gcal.create_event(event_type['start_time'].isoformat(), event_type['end_time'].isoformat(), event_type['title'], event_type['description'], attendees, send_updates=send_updates)                            
                        print(f'Successfully created event {event["id"]} for {event_type["title"]}')
                        calendar.set_gcal_id(session['course_id'], session['start_date'], event['id'], event_type['session_id'])
                        calendar.update_spreadsheet()
                        print(f"Google spreadsheet copied google calendar id for session {session['course_id']} - {event_type['title']}")                        

        elif args.update:
            if not latest_session:
                latest_session = [session]
            for event_type in event_list:
                if session[event_type['session_id']]:
                    event_id = session[event_type['session_id']]
                else:
                    if event_type['session_id'] == 'private_gcal_id':
                        print(f"This private Google Calendar event (course id : {session['course_id']}, start date: {event_type['start_time'].isoformat()}) cannot be updated because it has not been created.")  
                    elif event_type['session_id'] == 'post_mortem_private_gcal_id' and event_type['start_time'] != to_iso8061(latest_session[0]['end_date']):
                        print(f"This event (course id : {session['course_id']}, start date: {event_type['start_time'].isoformat()}) has no post-mortem Google Calendar because it is not the last session of the event. It couldn't be updated.")
                    elif event_type['session_id'] == 'post_mortem_private_gcal_id' and event_type['start_time'] == to_iso8061(latest_session[0]['end_date']):
                        print(f"This post mortem event (course id : {session['course_id']}, start date: {event_type['start_time'].isoformat()}) cannot be updated because it has not been created.")
                    event_id = ""

                if args.dry_run:
                    if not event_id:
                        print("Please note that this Google Calendar event has not been created.")
                    cmd = f"gcal.update_event({event_id}, {event_type['start_time'].isoformat()}, {event_type['end_time'].isoformat()}, {event_type['title']}, {event_type['description']}, {attendees}, send_updates={send_updates})"
                    print(f"Dry-run: would run {cmd}")
                else:
                    if event_id:
                        gcal.update_event(event_id, event_type['start_time'].isoformat(), event_type['end_time'].isoformat(), event_type['title'], event_type['description'], attendees, send_updates=send_updates)
                        print(f"Successfully updated event {event_id} for {event_type['title']}")

        elif args.delete:
            if not latest_session:
                latest_session = [session]
            for event_type in event_list:
                if session[event_type['session_id']]:
                    event_id = session[event_type['session_id']]
                else:
                    if event_type['session_id'] == 'private_gcal_id':
                        print(f"This private Google Calendar event (course id : {session['course_id']}, start date: {event_type['start_time'].isoformat()}) cannot be deleted because it does not exist.")  
                    elif event_type['session_id'] == 'post_mortem_private_gcal_id' and event_type['start_time'] != to_iso8061(latest_session[0]['end_date']):
                        print(f"This event (course id : {session['course_id']}, start date: {event_type['start_time'].isoformat()}) has no post-mortem Google Calendar entry because it is not the last session of the event. It cannot be deleted because it does not exist.")
                    elif event_type['session_id'] == 'post_mortem_private_gcal_id' and event_type['start_time'] == to_iso8061(latest_session[0]['end_date']):
                        print(f"This post-mortem event (course id : {session['course_id']}, start date: {event_type['start_time'].isoformat()}) cannot be deleted because it does not exist.")
                    event_id = ""

                if args.dry_run:
                    if not event_id:
                        print("Please note that this Google Calendar event has not been created.")
                    print(f"Dry-run: would delete event {event_id} ({event_type['title']}), send_updates={send_updates}")
                else:
                    if event_id:
                        gcal.delete_event(event_id, send_updates=send_updates)
                        print(f"Successfully deleted event {event_id} for {event_type['title']}")
                        calendar.set_gcal_id(session['course_id'], session['start_date'], '', event_type['session_id'])
                        calendar.update_spreadsheet()
                        print(f"Google spreadsheet deleted google calendar id for session {session['course_id']} - {event_type['title']}")

    except Exception as error:
        print(f"Error encountered when processing session {session}: %s" % error)


if not args.dry_run:
    calendar.update_spreadsheet()

