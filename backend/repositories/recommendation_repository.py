"""
Recommendation Repository.
"""

from typing import Optional, List, Dict, Any
from core.database import db


class RecommendationRepository:
    """Repository for recommendation operations."""
    
    def __init__(self):
        self.collection = db["recommendations"]
    
    async def insert(self, recommendation: Dict[str, Any]) -> str:
        """Insert a new recommendation."""
        await self.collection.insert_one(recommendation)
        return recommendation["id"]
    
    async def find_by_id(self, recommendation_id: str) -> Optional[Dict[str, Any]]:
        """Find recommendation by ID."""
        record = await self.collection.find_one({"id": recommendation_id}, {"_id": 0})
        records = await self._current_algorithm_records([record] if record else [])
        return records[0] if records else None

    async def _current_algorithm_records(self, records, status=None):
        for record in records:
            if not record.get("algorithm_analysis_run_id"):
                continue
            pr = await db["pull_requests"].find_one({"id": record["entity_id"], "project_id": record["project_id"]})
            analysis = await db["code_quality_runs"].find_one({"run_id": record["algorithm_analysis_run_id"], "project_id": record["project_id"]}, {"status": 1, "authority_review_required": 1})
            benchmark = await db["algorithm_benchmark_runs"].find_one({"run_id": record.get("benchmark_run_id"), "project_id": record["project_id"]},
                {"decision.revision_id": 1, "decision.revision_number": 1})
            decision = (benchmark or {}).get("decision") or {}
            revision_changed = (decision.get("revision_id") != record["decision_revision_id"] if record.get("decision_revision_id")
                                else decision.get("revision_number", 0) > 1)
            if (not pr or pr.get("head_sha") != record.get("head_sha")
                    or pr.get("algorithm_intelligence_run_id") != record["algorithm_analysis_run_id"] or pr.get("status") != "open"
                    or not analysis or analysis.get("status") == "superseded"
                    or analysis.get("authority_review_required") is True or not benchmark or revision_changed):
                record.update(status="obsolete", historical_only=True)
                await self.collection.update_one({"id": record["id"]}, {"$set": {"status": "obsolete", "historical_only": True}})
        return [record for record in records if status is None or record.get("status") == status]
    
    async def find_by_entity(
        self,
        entity_type: str,
        entity_id: str,
        status: Optional[str] = None,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Find recommendations for an entity."""
        query = {
            "entity_type": entity_type,
            "entity_id": entity_id
        }
        
        if status:
            query["status"] = status
        
        cursor = self.collection.find(query, {"_id": 0}).sort("priority", -1).limit(limit)
        return await self._current_algorithm_records(await cursor.to_list(length=limit), status)
    
    async def find_by_user(
        self,
        user_id: str,
        status: Optional[str] = None,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Find recommendations for a user."""
        query = {"target_user_id": user_id}
        
        if status:
            query["status"] = status
        
        cursor = self.collection.find(query, {"_id": 0}).sort("priority", -1).limit(limit)
        return await self._current_algorithm_records(await cursor.to_list(length=limit), status)
    
    async def find_by_role(
        self,
        role: str,
        project_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Find recommendations for a role."""
        query = {"target_roles": role}
        
        if project_id:
            query["project_id"] = project_id
        
        if status:
            query["status"] = status
        
        cursor = self.collection.find(query, {"_id": 0}).sort("priority", -1).limit(limit)
        return await self._current_algorithm_records(await cursor.to_list(length=limit), status)
    
    async def update_status(
        self,
        recommendation_id: str,
        status: str,
        updated_by: str,
        notes: Optional[str] = None
    ) -> bool:
        """Update recommendation status."""
        from datetime import datetime, timezone
        
        record = await self.find_by_id(recommendation_id)
        if record and record.get("historical_only"):
            return False
        update_data = {
            "status": status,
            "status_updated_at": datetime.now(timezone.utc).isoformat(),
            "status_updated_by": updated_by
        }
        
        if notes:
            update_data["implementation_notes"] = notes
        
        query = {"id": recommendation_id}
        if record and record.get("algorithm_analysis_run_id"):
            query["historical_only"] = {"$ne": True}
            query["status"] = {"$ne": "obsolete"}
        result = await self.collection.update_one(query, {"$set": update_data})
        return result.modified_count > 0
    
    async def link_to_pr(
        self,
        recommendation_id: str,
        pr_id: str
    ) -> bool:
        """Link recommendation to implementing PR."""
        result = await self.collection.update_one(
            {"id": recommendation_id},
            {"$set": {"related_pr_id": pr_id}}
        )
        return result.modified_count > 0
    
    async def mark_obsolete(
        self,
        entity_type: str,
        entity_id: str
    ) -> int:
        """Mark all pending recommendations for an entity as obsolete."""
        from datetime import datetime, timezone
        
        result = await self.collection.update_many(
            {
                "entity_type": entity_type,
                "entity_id": entity_id,
                "status": "pending"
            },
            {"$set": {
                "status": "obsolete",
                "status_updated_at": datetime.now(timezone.utc).isoformat()
            }}
        )
        return result.modified_count
    
    async def get_pending_count(self, user_id: Optional[str] = None) -> int:
        """Get count of pending recommendations."""
        query = {"status": "pending"}
        
        if user_id:
            query["target_user_id"] = user_id
        
        return await self.collection.count_documents(query)
