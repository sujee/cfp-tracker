---
type: cfp
event_name:
event_date:
event_type: conference
location:
country:
cfp_close:
topics: []
benefits: []
languages: []
event_url:
cfp_url:
source: manual
priority: Unassigned
status: new
priority_reason:
evaluated_by:
evaluated_date:
submissions: []
curated_fields: []
created:
updated:
---

```
type:     cfp
source:   manual | developers.events | cfp.ninja | confs.tech   (manual = never overwritten by the pipeline)
priority: P0 | P1 | P2 | P3 | Unassigned
              P0  must consider (PyCon US, AI Engineer World's Fair)
              P1  strong candidate (PyData, QCon, Ray Summit)
              P2  potentially interesting (smaller technical, regional)
              P3  low relevance (unrelated topics, impractical travel)
              Unassigned  not yet evaluated (newly downloaded CFPs)
status:   new | shortlisted | dismissed | submitted
              new          not yet reviewed
              shortlisted  interested in submitting
              dismissed    decided not to pursue
              submitted    proposal submitted
priority_reason:  one line on why the priority was chosen (optional)
evaluated_by:     who set priority/status (optional)
evaluated_date:   YYYY-MM-DD of the last evaluation (optional)
event_date:   conference start date, YYYY-MM-DD (or leave empty / TBA)
event_type:   conference | summit | workshop | meetup | hackathon | webinar | other
cfp_close:    submission deadline, YYYY-MM-DD (or free text like "Early 2027")
country:  USA | UK | Online | <country name> | (empty)   (canonicalised on write)
topics:   [ai, agents, ...]
benefits: [travel, hotel, honorarium]   # add only when the organizer states it
languages: [english]                    # from developers.events tags; empty for other sources
submissions: ["[[my-talk]]", ...]       # wiki links, preserved across refreshes
curated_fields: [location, country]     # optional; source fields you own (kept on conflict)
created:  ISO timestamp of the note's first refresh (pipeline fills it)
updated:  ISO timestamp the source data last changed (pipeline fills it)
```

# {{title}}

## Notes

_Add notes here._
