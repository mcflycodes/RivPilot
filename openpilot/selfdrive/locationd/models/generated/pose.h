#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_2753667128402495259);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_2625188165668825557);
void pose_H_mod_fun(double *state, double *out_6790463842423667340);
void pose_f_fun(double *state, double dt, double *out_3776048085992384559);
void pose_F_fun(double *state, double dt, double *out_8300016174823923922);
void pose_h_4(double *state, double *unused, double *out_5675926827781166716);
void pose_H_4(double *state, double *unused, double *out_1409841041549557427);
void pose_h_10(double *state, double *unused, double *out_8750987864429512631);
void pose_H_10(double *state, double *unused, double *out_6717007971641270917);
void pose_h_13(double *state, double *unused, double *out_238562486394747173);
void pose_H_13(double *state, double *unused, double *out_9020472249866258356);
void pose_h_14(double *state, double *unused, double *out_8020118018952404785);
void pose_H_14(double *state, double *unused, double *out_5373081897889041956);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}