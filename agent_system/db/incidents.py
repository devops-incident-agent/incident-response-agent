"""MongoDB storage for monitored services and their incidents."""

from datetime import UTC, datetime

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument


class IncidentStore:
    def __init__(self, uri: str, database: str):
        self.client = MongoClient(uri, serverSelectionTimeoutMS=3000)
        self.records = self.client[database]["incidents"]
        self.services = self.client[database]["services"]
        for field in ("id", "prometheus_job", "scrape_url", "azure_resource"):
            self.services.create_index(field, unique=True)
        self.records.create_index("incident_id", unique=True)
        self.records.create_index(
            [("scrape_url", ASCENDING)],
            unique=True,
            partialFilterExpression={"active": True},
        )
        self.records.create_index([("detected_at", DESCENDING)])

    def list_incidents(self):
        return list(self.records.find({}, {"_id": 0}).sort("detected_at", DESCENDING))

    def list_services(self):
        return list(self.services.find({}, {"_id": 0}).sort("name", ASCENDING))

    def get_service(self, service_id):
        return self.services.find_one({"id": service_id}, {"_id": 0})

    def add_service(self, service):
        self.services.insert_one(dict(service))

    def update_service_policy(self, service_id, policy):
        return self.services.find_one_and_update(
            {"id": service_id}, {"$set": policy}, projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )

    def active_incident(self, target: str):
        return self.records.find_one({"active": True, "scrape_url": target}, {"_id": 0})

    def get(self, incident_id: str):
        return self.records.find_one({"incident_id": incident_id}, {"_id": 0})

    def create(self, incident):
        self.records.insert_one(dict(incident))

    def update(self, incident_id, fields):
        self.records.update_one({"incident_id": incident_id}, {"$set": fields})

    def resolve_pending_recovery(self, incident_id, verification):
        result = self.records.update_one(
            {"incident_id": incident_id, "status": "awaiting_approval", "approved": None},
            {"$set": {
                **verification,
                "active": False,
                "action_result": "The error rate recovered before approval. No recovery action was executed.",
            }},
        )
        return result.modified_count == 1

    def claim_decision(self, incident_id, approved):
        return self.records.find_one_and_update(
            {"incident_id": incident_id, "status": "awaiting_approval", "approved": None},
            {
                "$set": {
                    "approved": approved,
                    "decision_at": datetime.now(UTC).isoformat(),
                    "status": "open",
                    "recovery_started": True,
                    "action_result": "Recovery decision recorded. Processing the decision.",
                }
            },
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
