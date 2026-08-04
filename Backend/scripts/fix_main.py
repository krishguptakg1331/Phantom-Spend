import re

with open('main.py', 'r') as f:
    content = f.read()

analyze_func = """@app.post("/api/analyze")
async def analyze_cost(request: AnalyzeRequest, current_user_id: str = Depends(get_current_user)):
    \"\"\"
    Full pipeline: Scan → Detect → AI Analysis → Save to DB.

    Progress is streamed via WebSocket at /ws/progress/{analysis_id}.
    \"\"\"
    # Create analysis record in DB
    analysis_id = request.analysis_id or str(uuid.uuid4())
    try:
        db_id = await create_analysis(
            user_id=request.user_id,
            region=request.region,
        )
        if not request.analysis_id:
            analysis_id = db_id
    except Exception:
        pass  # DB might not be available; continue without persistence

    async def _run_analysis(aid: str):
        # Step 1: Scan resources
        await progress_manager.send_progress(aid, "scanning", 10, f"Starting {request.provider.upper()} scan...")
        
        try:
            # Determine scanner dynamically
            if request.provider.lower() == "aws":
                from aws_scanner import scan_aws_resources
                scan_func = scan_aws_resources
            elif request.provider.lower() == "azure":
                from azure_scanner import scan_azure_resources
                scan_func = scan_azure_resources
            elif request.provider.lower() == "gcp":
                from gcp_scanner import scan_gcp_resources
                scan_func = scan_gcp_resources
            else:
                raise HTTPException(status_code=400, detail="Unsupported cloud provider")

            scan_result = await asyncio.to_thread(scan_func, request.region, True)
        except (AWSCredentialsError, GCPCredentialsError) as e:
            await progress_manager.send_progress(aid, "error", 0, f"Credentials error: {e}")
            raise HTTPException(status_code=401, detail={"error": "credentials_error", "message": str(e)})
        except (AWSRegionError, AWSScannerError, GCPScannerError) as e:
            await progress_manager.send_progress(aid, "error", 0, f"Scan error: {e}")
            raise HTTPException(status_code=500, detail={"error": "scanner_error", "message": str(e)})

        await progress_manager.send_progress(
            aid, "scanning", 40,
            f"Found {scan_result['total_resources']} resources in {request.region}"
        )

        # Step 2: Rule-based cost detection
        await progress_manager.send_progress(aid, "scanning", 100, "Scan complete")
        await progress_manager.send_progress(aid, "detecting", 50, "Running cost detection rules...")
        cost_flags = detect_cost_flags(scan_result)
        total_savings = sum(f.get("estimated_monthly_savings", 0) for f in cost_flags)

        await progress_manager.send_progress(
            aid, "detecting", 60,
            f"Detected {len(cost_flags)} cost issues (est. ${total_savings:.2f}/month savings)"
        )

        # Step 3: AI analysis
        await progress_manager.send_progress(aid, "detecting", 100, "Cost detection complete")
        await progress_manager.send_progress(aid, "analyzing", 70, "Analyzing costs with AI...")
        try:
            await update_analysis_status(aid, "analyzing")
        except Exception:
            pass

        try:
            analysis = await analyze_resources(scan_result, cost_flags=cost_flags)
        except AIAnalyzerError as e:
            await progress_manager.send_progress(aid, "error", 70, f"AI analysis failed: {e}")
            try:
                await update_analysis_status(aid, "partial")
                await save_analysis_result(
                    analysis_id=aid,
                    resources_scanned=scan_result['total_resources'],
                    issues_found=len(cost_flags),
                    estimated_savings=float(total_savings),
                    analysis_result={},
                    detection_result={"flags": cost_flags, "total_flags": len(cost_flags)},
                )
            except Exception:
                pass
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "ai_analysis_error",
                    "message": str(e),
                    "analysis_id": aid,
                    "detection": {
                        "total_flags": len(cost_flags),
                        "total_estimated_monthly_savings": round(total_savings, 2),
                        "flags": cost_flags,
                    },
                },
            )

        # Step 4: Save to database
        await progress_manager.send_progress(aid, "analyzing", 100, "AI Analysis complete")
        await progress_manager.send_progress(aid, "saving", 90, "Storing results in database...")
        ai_issues = len(analysis.get("issues", []))
        ai_savings = analysis.get("total_estimated_monthly_savings", 0)

        try:
            await save_analysis_result(
                analysis_id=aid,
                resources_scanned=scan_result['total_resources'],
                issues_found=ai_issues,
                estimated_savings=float(ai_savings),
                analysis_result=analysis,
                detection_result={"flags": cost_flags, "total_flags": len(cost_flags)},
            )
            await update_analysis_status(aid, "completed")
        except Exception as e:
            print(f"Failed to save to DB: {e}")
            pass

        await progress_manager.send_progress(aid, "saving", 100, "Save complete")
        await progress_manager.send_progress(aid, "complete", 100, "Analysis complete!")
        
        return {
            "success": True,
            "analysis_id": aid,
            "scan": {
                "region": scan_result["region"],
                "account_id": scan_result["account_id"],
                "total_resources": scan_result["total_resources"],
                "resource_summary": scan_result["resource_summary"],
            },
            "detection": {
                "total_flags": len(cost_flags),
                "total_estimated_monthly_savings": round(total_savings, 2),
                "flags": cost_flags,
            },
            "ai_analysis": analysis
        }

    # Wrap the logic in an async task so it can be canceled
    task = asyncio.create_task(_run_analysis(analysis_id))
    active_analyses[analysis_id] = task
    try:
        return await task
    except asyncio.CancelledError:
        await progress_manager.send_progress(analysis_id, "error", 100, "Analysis was stopped.")
        raise HTTPException(status_code=400, detail="Analysis cancelled")
    finally:
        active_analyses.pop(analysis_id, None)
"""

content = re.sub(r'@app\.post\("/api/analyze"\)\nasync def analyze_cost.*?(?=\n\n# ─── History Endpoints)', analyze_func, content, flags=re.DOTALL)

with open('main.py', 'w') as f:
    f.write(content)
