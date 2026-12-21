The account service checks position evidence for the requested side and verifies margin and leverage changes. The order service signs one submission, checks its acknowledgement and recovers by the original client order ID if the response is lost. A failed lookup keeps the outcome unknown. Only a fresh lookup after the acceptance window can confirm absence.

Use the executed quantity and average price of a settled order. A canceled or expired order may have a partial fill. Persist the original order identity in the application before submitting.
