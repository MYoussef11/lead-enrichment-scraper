from typing import List, Dict, Any, Tuple
import logging
from sentence_transformers import SentenceTransformer
import faiss
import numpy as np
from config import EMBEDDING_MODEL_NAME

logger = logging.getLogger(__name__)

class RAGSystem:
    """
    Handles the creation of a FAISS index from contact data and performs
    semantic searches against it.
    """
    def __init__(self, contacts: List[Dict[str, Any]]):
        """
        Initializes the RAG system by building an index from the provided contacts.

        Args:
            contacts: A list of contact dictionaries from the database.
        """
        self.model = SentenceTransformer(EMBEDDING_MODEL_NAME)
        self.contacts = contacts
        self.chunks = [self._create_text_chunk(c) for c in self.contacts]
        self.index = self._build_index()

    @staticmethod
    def _create_text_chunk(contact: Dict[str, Any]) -> str:
        """
        Serializes a contact's data into a single text block for embedding.

        This static method ensures consistent chunk creation across the system.

        Args:
            contact: A dictionary representing a contact from the database.

        Returns:
            A formatted string containing the contact's key information.
        """
        # This text block is the "document" that gets embedded for each contact.
        # It combines the most relevant fields for semantic search.
        chunk_parts = [
            f"Name: {contact.get('name', 'N/A')}",
            f"Job Title: {contact.get('job_title', 'N/A')}",
            f"Company: {contact.get('company', 'N/A')}",
            f"About: {contact.get('about', 'N/A')}"
        ]
        
        # Include salary information if it exists.
        if contact.get('total_pay_and_benefits'):
            chunk_parts.append(
                f"Public Salary Info ({contact.get('salary_year', 'N/A')}): "
                f"{contact.get('total_pay_and_benefits')}"
            )
        
        return "\n".join(chunk_parts)

    def _build_index(self) -> faiss.Index:
        """
        Creates and populates a FAISS index from the generated text chunks.

        Returns:
            A populated FAISS index ready for searching.
        """
        logger.info("Generating embeddings for %s contacts...", len(self.chunks))
        embeddings = self.model.encode(
            self.chunks,
            normalize_embeddings=True,
            show_progress_bar=True
        )
        logger.info("Embedding generation complete.")
        
        index = faiss.IndexFlatIP(embeddings.shape[1])
        index.add(embeddings.astype(np.float32))
        logger.info("FAISS index built successfully.")
        return index

    def search(self, query: str, k: int = 1) -> List[Tuple[float, Dict[str, Any], str]]:
        """
        Performs a semantic search against the index.

        Args:
            query: The search query string.
            k: The number of top results to return.

        Returns:
            A list of tuples. Each tuple contains:
            (similarity_score, original_contact_dictionary, matched_text_chunk)
        """
        query_vector = self.model.encode([query], normalize_embeddings=True)
        scores, indices = self.index.search(query_vector.astype(np.float32), k)
        
        results = []
        for score, idx in zip(scores[0], indices[0]):
            if idx != -1:
                # Return the score, the original contact, and the text chunk.
                results.append((
                    float(score),
                    self.contacts[idx],
                    self.chunks[idx]
                ))
        return results
