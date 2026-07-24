import os
import json
import re
from typing import Dict, Any, List

import config

def load_wordlist() -> Dict[str, Any]:
    path = os.path.join(config.DATA_DIR, "oet_wordlist.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def calculate_vocabulary_coverage(transcripts: List[str]) -> Dict[str, Any]:
    """
    Parses all transcripts and checks coverage against the OET wordlist.
    Returns:
        {
            "used_count": int,
            "total_count": int,
            "percentage": int,
            "unlocked": [ {"jargon": "...", "layman_term": "...", "category": "..."} ],
            "locked": [ {"jargon": "...", "layman_term": "...", "category": "..."} ]
        }
    """
    wordlist = load_wordlist()
    if not wordlist:
        return {"used_count": 0, "total_count": 0, "percentage": 0, "unlocked": [], "locked": []}

    # Flatten all user utterances into a single lowercased string
    all_user_text = []
    for t_json in transcripts:
        try:
            turns = json.loads(t_json)
            for turn in turns:
                if turn.get("role") == "user":
                    all_user_text.append(turn.get("text", "").lower())
        except Exception:
            continue
    
    full_text = " " + " ".join(all_user_text) + " "
    
    unlocked = []
    locked = []
    
    # Process regular categories
    for category, items in wordlist.items():
        # communication_phrases uses a different format ("phrases" instead of "layman_term")
        if category == "communication_phrases":
            for item in items:
                intent = item.get("intent", "")
                phrases = item.get("phrases", [])
                
                # Check if ANY of the phrases were used
                used = False
                used_phrase = ""
                for p in phrases:
                    # Simple substring match (could be regex \b for boundaries if needed)
                    if p.lower() in full_text:
                        used = True
                        used_phrase = p
                        break
                
                entry = {"jargon": intent.replace("_", " ").title(), "layman_term": ", ".join(phrases), "category": "Communication Phrases"}
                if used:
                    unlocked.append(entry)
                else:
                    locked.append(entry)
        else:
            cat_name = category.replace("_", " ").title()
            for item in items:
                jargon = item.get("jargon", "")
                layman = item.get("layman_term", "")
                
                # layman_term might be comma separated "fainting, passing out"
                # We split by comma and check if ANY synonym was used.
                synonyms = [s.strip().lower() for s in layman.split(",")]
                used = False
                for syn in synonyms:
                    if syn in full_text:
                        used = True
                        break
                
                entry = {"jargon": jargon, "layman_term": layman, "category": cat_name}
                if used:
                    unlocked.append(entry)
                else:
                    locked.append(entry)
                    
    total = len(unlocked) + len(locked)
    percentage = int((len(unlocked) / total * 100)) if total > 0 else 0
    
    return {
        "used_count": len(unlocked),
        "total_count": total,
        "percentage": percentage,
        "unlocked": unlocked,
        "locked": locked
    }
