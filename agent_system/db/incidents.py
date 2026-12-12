"""MongoDB storage for the live, single-target incident service."""

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument


class IncidentStore:
    def __init__(self, uri: str, database: str):
        self.client = MongoClient(uri, serverSelectionTimeoutMS=3000)
        self.records = self.client[database]["incidents"]
        self.records.create_index("incident_id", unique=True)
        self.records.create_index(
            [("scrape_url", ASCENDING)],
            unique=True,
            partialFilterExpression={"active": True},
        )
        self.records.create_index([("detected_at", DESCENDING)])

    def list_incidents(self):
        return list(self.records.find({}, {"_id": 0}).sort("detected_at", DESCENDING))

    def active_incident(self, target: str):
        return self.records.find_one({"active": True, "scrape_url": target}, {"_id": 0})

    def get(self, incident_id: str):
        return self.records.find_one({"incident_id": incident_id}, {"_id": 0})

    def create(self, incident):
        self.records.insert_one(dict(incident))

    def update(self, incident_id, fields):
        self.records.update_one({"incident_id": incident_id}, {"$set": fields})

    def claim_decision(self, incident_id, approved):
        return self.records.find_one_and_update(
            {"incident_id": incident_id, "status": "awaiting_approval", "approved": None},
            {"$set": {"approved": approved, "status": "open", "recovery_started": True}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
